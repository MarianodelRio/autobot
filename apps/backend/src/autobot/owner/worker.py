"""Procesamiento privilegiado (`worker-owner`, conexión `"owner"`) de peticiones
`OwnerChangeRequest` encoladas en `owner_changes` (ADR-035).

Solo lo importa `runtime/jobs.py` al ejecutar `process_owner_change`. Delega la escritura
real en `autobot.owner.actions.apply` y `revert` sin modificar su lógica."""

from __future__ import annotations

import logging
from pathlib import PurePosixPath
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from autobot.ops.logging import bind, contextual
from autobot.owner import actions
from autobot.runtime import notifications
from autobot.runtime.context import build_context
from autobot.runtime.jobs import RETRYABLE
from autobot.runtime.models import Channel, OwnerChangeRequest
from autobot.tenancy.registry import tenant_by_id
from core.pack import OwnerActionAnswers, OwnerActionWrite

log = logging.getLogger(__name__)
MAX_ERROR_LENGTH = 500
# El dueño nunca ve el mensaje interno de la excepción (p. ej. `StoreError`): motivos
# cortos y genéricos (F1).
_VALIDATION_REASON = "no cumple las condiciones del negocio en este momento"
_RETRIES_EXHAUSTED_REASON = "ha fallado varias veces seguidas"


def _mark_failed_and_notify(
    request_id: UUID, tenant_id: UUID | None, error: str, reason: str
) -> None:
    """Marca `failed` la petición (si seguía `pending`) y, solo entonces, encola el aviso al
    dueño: nunca dos veces para la misma fila."""
    updated = (
        OwnerChangeRequest.objects.using("owner")
        .filter(pk=request_id, status=OwnerChangeRequest.Status.PENDING)
        .update(
            status=OwnerChangeRequest.Status.FAILED,
            error=error,
            processed_at=timezone.now(),
        )
    )
    if updated and tenant_id is not None:
        notifications.notify_owner_change_failed(tenant_id, request_id, reason)


def _recalculate_write(req: OwnerChangeRequest) -> OwnerActionWrite:
    """Lo que hay que escribir para `req`, según la acción del catálogo del negocio. Los
    campos `dataset`, `path`, `content` y `special_id` de la fila no se usan: `fp_app` puede
    insertar en la tabla y aquí se escribe sin RLS."""
    tenant = tenant_by_id(req.tenant_id)
    if tenant is None or tenant.pack is None or tenant.pack.name != req.pack:
        raise ValueError(f"El negocio de la petición no tiene el pack '{req.pack}'")
    action = next((a for a in tenant.pack.owner_actions if a.id == req.action), None)
    if action is None:
        raise ValueError(f"El pack '{req.pack}' no tiene la acción '{req.action}'")
    ctx = build_context(tenant, Channel.MAIN, contact=None, state={}, event_id=None)
    answers = OwnerActionAnswers(target=req.target or None, date=req.date, text=req.reason or None)
    return action.apply(ctx, answers)


@contextual
def process_request(request_id: UUID, *, last_attempt: bool = False) -> None:
    """Aplica o revierte una `OwnerChangeRequest` pendiente usando la conexión `"owner"`.

    Idempotente: si la fila no existe (p. ej. negocio purgado) o ya no está `pending`,
    no hace nada. Los errores transitorios (`RETRYABLE`) se propagan sin marcar `failed`
    para que Procrastinate reintente, salvo que `last_attempt` (ya agotó
    `OWNER_CHANGE_RETRY`): entonces también marca `failed` y avisa al dueño. Los errores
    definitivos marcan `status="failed"` fuera de la transacción abortada, avisan al dueño y
    se relanzan para abrir incidencia `failed_job`."""
    bind(request_id=str(request_id))
    tenant_id: UUID | None = None
    try:
        with transaction.atomic(using="owner"):
            req = (
                OwnerChangeRequest.objects.using("owner")
                .select_for_update(of=("self",))
                .select_related("tenant", "bounded_change", "bounded_change__tenant")
                .filter(pk=request_id)
                .first()
            )
            if req is None:
                log.warning("owner_change_request %s no encontrada; omitida", request_id)
                return
            if req.status != OwnerChangeRequest.Status.PENDING:
                return
            tenant_id = req.tenant_id
            bind(tenant=req.tenant.slug)
            if req.kind == OwnerChangeRequest.Kind.APPLY:
                if req.date is None:
                    raise ValueError("La petición apply requiere fecha")
                write = _recalculate_write(req)
                change = actions.apply(
                    req.tenant,
                    pack=req.pack,
                    action=req.action,
                    target=req.target,
                    fecha=req.date,
                    reason=req.reason,
                    special_id=PurePosixPath(write.path).stem,
                    dataset=write.dataset,
                    path=write.path,
                    content=write.content,
                )
                req.bounded_change = change
            elif req.kind == OwnerChangeRequest.Kind.REVERT:
                target_change = req.bounded_change
                if target_change is None:
                    raise ValueError("La petición revert requiere bounded_change")
                if target_change.tenant_id != req.tenant_id:
                    raise ValueError("El cambio acotado no pertenece al negocio de la petición")
                actions.revert(target_change)
            else:
                raise ValueError(f"Tipo de petición desconocido: {req.kind}")

            req.status = OwnerChangeRequest.Status.DONE
            req.error = ""
            req.processed_at = timezone.now()
            req.save(
                using="owner",
                update_fields=["bounded_change", "status", "error", "processed_at"],
            )
    except RETRYABLE as exc:
        if not last_attempt:
            raise
        _mark_failed_and_notify(
            request_id, tenant_id, str(exc)[:MAX_ERROR_LENGTH], _RETRIES_EXHAUSTED_REASON
        )
        raise
    except Exception as exc:
        _mark_failed_and_notify(
            request_id, tenant_id, str(exc)[:MAX_ERROR_LENGTH], _VALIDATION_REASON
        )
        raise
