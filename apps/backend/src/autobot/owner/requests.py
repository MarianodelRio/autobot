"""Encolado sin privilegios (`fp_app`) de peticiones de cambios acotados del dueño
(ADR-035).

Este módulo lo llaman el motor de diálogo (`owner/dialog.py`) y «Mis cambios»
(`owner/menu.py`) desde `worker-inbound`: nunca importa `autobot.owner.actions` ni
`autobot.tenancy.store`, ni abre la conexión `"owner"` (C-05). Escribe una fila en
`owner_change_request` y encola solo su id en `owner_changes` con candado por negocio
(`ownerchange:<tenant_id>`)."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from django.db import transaction

from autobot.runtime.jobs import OWNER_CHANGES, PROCESS_OWNER_CHANGE
from autobot.runtime.locks import owner_change_lock
from autobot.runtime.models import OwnerChangeRequest
from autobot.runtime.queue import enqueue
from autobot.tenancy.models import OwnerBoundedChange


def enqueue_apply(
    tenant_id: UUID,
    *,
    pack: str,
    action: str,
    target: str,
    fecha: date,
    reason: str,
    special_id: str,
    dataset: str,
    path: str,
    content: str,
) -> OwnerChangeRequest:
    """Registra una petición `apply` como `fp_app` y la encola para `worker-owner`."""
    with transaction.atomic(using="default"):
        request = OwnerChangeRequest.objects.using("default").create(
            tenant_id=tenant_id,
            kind=OwnerChangeRequest.Kind.APPLY,
            pack=pack,
            action=action,
            target=target,
            date=fecha,
            reason=reason,
            special_id=special_id,
            dataset=dataset,
            path=path,
            content=content,
        )
        enqueue(
            PROCESS_OWNER_CHANGE,
            {"request_id": str(request.id)},
            queue=OWNER_CHANGES,
            lock=owner_change_lock(tenant_id),
            alias="default",
        )
    return request


def enqueue_revert(tenant_id: UUID, bounded_change_id: int) -> OwnerChangeRequest:
    """Registra una petición `revert` como `fp_app` y la encola para `worker-owner`.

    Comprueba en `"default"` (`fp_app` tiene `SELECT` sobre `owner_bounded_change`) que el
    cambio pertenece a `tenant_id` antes de encolar."""
    exists = (
        OwnerBoundedChange.objects.using("default")
        .filter(pk=bounded_change_id, tenant_id=tenant_id)
        .exists()
    )
    if not exists:
        raise ValueError(
            f"El cambio acotado {bounded_change_id} no existe o no pertenece al negocio"
        )
    with transaction.atomic(using="default"):
        request = OwnerChangeRequest.objects.using("default").create(
            tenant_id=tenant_id,
            kind=OwnerChangeRequest.Kind.REVERT,
            bounded_change_id=bounded_change_id,
        )
        enqueue(
            PROCESS_OWNER_CHANGE,
            {"request_id": str(request.id)},
            queue=OWNER_CHANGES,
            lock=owner_change_lock(tenant_id),
            alias="default",
        )
    return request
