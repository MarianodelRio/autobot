"""Escritura y registro de los cambios acotados que el dueño de un negocio aplica desde
el bot sobre su propio dataset, sin pasar por el operador ni por la biblioteca (ADR-013).

Este servicio es genérico: recibe ya construido el fichero a escribir (o a quitar) y lo
que hace falta para registrarlo y revertirlo, pero no interpreta su contenido ni sabe qué
pack lo ha generado. Eso lo decide el catálogo de acciones de cada pack
(`core/pack.py`, `packs/<pack>/`, CHG-7.1/7.2)."""

from __future__ import annotations

from datetime import date

from django.db import transaction
from django.utils import timezone

from autobot.tenancy.models import OwnerBoundedChange, Tenant
from autobot.tenancy.store.datasets import import_dataset, latest_version

# El autor que queda en `tenant_dataset_version.author` y en `audit_event`: identifica
# que la escritura vino del propio dueño, nunca su teléfono ni su nombre (AC-07).
ACTOR = "owner:bounded_change"


@transaction.atomic(using="owner")
def apply(
    tenant: Tenant,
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
) -> OwnerBoundedChange:
    """Añade o sustituye `path` dentro de `dataset` con `content`, sobre la última
    versión vigente, y registra el cambio. Si un reintento del webhook repite la misma
    acción vigente (mismo `special_id`, AC-08), devuelve el registro ya existente sin
    escribir una segunda vez."""
    existing = (
        OwnerBoundedChange.objects.using("owner")
        .select_for_update()
        .filter(tenant=tenant, pack=pack, special_id=special_id, reverted_at__isnull=True)
        .first()
    )
    if existing is not None:
        return existing
    current = latest_version(tenant.id, dataset)
    files = dict(current.files) if current else {}
    files[path] = content
    version = import_dataset(
        tenant.slug, dataset, files, actor=ACTOR, comment=f"Cambio del dueño: {action}"
    )
    return OwnerBoundedChange.objects.using("owner").create(
        tenant=tenant,
        pack=pack,
        action=action,
        target=target,
        date=fecha,
        reason=reason,
        special_id=special_id,
        dataset=dataset,
        path=path,
        dataset_version=version if version is not None else (current.version if current else 1),
    )


@transaction.atomic(using="owner")
def revert(change: OwnerBoundedChange) -> OwnerBoundedChange:
    """Reconstruye el dataset de `change` sin su fichero y marca `reverted_at`. Revertir
    un cambio ya revertido no hace nada (idempotente)."""
    if change.reverted_at is not None:
        return change
    current = latest_version(change.tenant_id, change.dataset)
    files = dict(current.files) if current else {}
    files.pop(change.path, None)
    import_dataset(
        change.tenant.slug,
        change.dataset,
        files,
        actor=ACTOR,
        comment=f"Revertido: {change.action}",
    )
    change.reverted_at = timezone.now()
    change.save(using="owner", update_fields=["reverted_at"])
    return change
