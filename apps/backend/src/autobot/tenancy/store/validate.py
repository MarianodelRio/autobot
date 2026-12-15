"""Validation of a candidate tenant against the rest of the platform, and the
serialization lock every write takes first."""

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from django.db.models import Exists, OuterRef, Q, QuerySet
from pydantic import ValidationError

from autobot.tenancy.models import ConfigRevision, Tenant, TenantDocumentVersion
from autobot.tenancy.registry import (
    TenantSource,
    identity_keys,
    load_registry,
    read_config,
    sources_from_database,
)
from autobot.tenancy.schema import TenantDocument
from autobot.tenancy.store.errors import StoreError, validated_document, validation_error
from packs import registry as packs_registry

INVALID = "La configuración no es válida"


def current_sources(alias: str = "owner") -> list[TenantSource]:
    return sources_from_database(alias)[1]


def source_of(slug: str, alias: str = "owner") -> TenantSource | None:
    """The source of one tenant only: its document, datasets and secrets, without reading
    nor decrypting those of the others."""
    ids = list(Tenant.objects.using(alias).filter(slug=slug).values_list("id", flat=True))
    if not ids:
        return None
    sources = read_config(alias, fingerprints=False, only=ids).sources
    return sources[0] if sources else None


def require_source(slug: str) -> TenantSource:
    source = source_of(slug)
    if source is None:
        raise StoreError("not_found", "No se encuentra el negocio")
    return source


def find_source(slug: str, sources: list[TenantSource]) -> TenantSource:
    for source in sources:
        if isinstance(source.document, dict) and source.document.get("slug") == slug:
            return source
    raise StoreError("not_found", "No se encuentra el negocio")


def lock() -> ConfigRevision:
    return ConfigRevision.objects.using("owner").select_for_update().get(pk=1)


def _calendar_key(document: Mapping[str, Any]) -> str | None:
    config = document.get("config")
    value = config.get("calendar_id") if isinstance(config, dict) else None
    # Google calendar ids are e-mail-like, so case does not distinguish them.
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


def _latest_documents(excluding: Any) -> QuerySet[TenantDocumentVersion]:
    """The current document row of every tenant but `excluding` (its id)."""
    newer = TenantDocumentVersion.objects.using("owner").filter(
        tenant_id=OuterRef("tenant_id"), version__gt=OuterRef("version")
    )
    return (
        TenantDocumentVersion.objects.using("owner")
        .filter(~Exists(newer))
        .exclude(tenant_id=excluding)
    )


def _same_id(document: Any, tenant_id: Any) -> bool:
    return isinstance(document, dict) and str(document.get("id")) == str(tenant_id)


def _reject_shared_calendar(document: Mapping[str, Any]) -> None:
    """Two businesses on one Google calendar would book over each other's events and
    read each other's appointments: refuse it at save time. Offboarded businesses no
    longer use theirs, so they do not count. Only the documents that mention this
    calendar are read: the database narrows them down and the exact comparison is made
    here, as it always was."""
    mine = _calendar_key(document)
    if mine is None or document.get("status") == "offboarded":
        return
    rows = _latest_documents(document["id"]).filter(document__config__calendar_id__icontains=mine)
    for row in rows.values_list("document", flat=True):
        if (
            isinstance(row, dict)
            and not _same_id(row, document["id"])
            and row.get("status") != "offboarded"
            and _calendar_key(row) == mine
        ):
            raise StoreError(
                "validation_error", INVALID, ["config.calendar_id: ya lo usa otro negocio"]
            )


def _repeated_identity(document: TenantDocument) -> list[str]:
    """Which of the keys that identify the candidate (`public_id`, `phone_number_id`)
    another tenant already holds. Only the documents that share a value are read; an
    offboarded business still counts (its number and public id stay reserved), and one
    whose document does not validate does not (it is left out of the registry)."""
    keys = {name: value for name, value in identity_keys(document) if name != "id"}
    if not keys:
        return []
    narrow = Q()
    if "public_id" in keys:
        narrow |= Q(document__channel__public_id=keys["public_id"])
    if "phone_number_id" in keys:
        narrow |= Q(document__channel__phone_number_id=keys["phone_number_id"])
    taken: set[str] = set()
    for row in _latest_documents(document.id).filter(narrow).values_list("document", flat=True):
        if _same_id(row, document.id):
            continue
        try:
            other = TenantDocument.model_validate(row)
        except ValidationError:
            continue
        taken.update(name for name, value in identity_keys(other) if keys.get(name) == value)
    return [name for name in ("public_id", "phone_number_id") if name in taken]


def _check_pack_config(document: dict[str, Any]) -> None:
    pack = packs_registry.PACKS.get(document["pack"])
    if pack is None:
        raise StoreError("validation_error", INVALID, ["pack: pack no disponible"])
    try:
        pack.config_schema.model_validate(document["config"])
    except ValidationError as error:
        raise validation_error(error, "config.") from None


def _check_registry(slug: str, candidate: TenantSource) -> None:
    """Load the candidate as it would be and refuse it if it comes out degraded,
    ambiguous or rejected. What it shares with the other tenants (`_repeated_identity`)
    is checked apart, with queries."""
    registry = load_registry([candidate], packs_registry.PACKS)
    tenant = registry.by_slug.get(slug)
    if slug in registry.errors or tenant is None:
        raise StoreError(
            "validation_error", "El documento no es válido", ["document: documento no válido"]
        )
    duplicate = _repeated_identity(tenant.document)
    if tenant.is_degraded or duplicate:
        # Surface the real reason (e.g. a bus town missing from its dataset)
        # instead of a generic, unhelpful message.
        details = (
            [f"{name}: valor repetido" for name in duplicate]
            or [f"datasets: {reason}" for reason in tenant.degraded]
            or ["datasets: datos no válidos"]
        )
        raise StoreError("validation_error", INVALID, details)


def validate_candidate(source: TenantSource) -> None:
    """The candidate alone, plus the few rules between businesses, under the lock of
    `config_revision` that every write holds."""
    document = validated_document(source.document)
    source = replace(source, document=document)
    if any(not isinstance(name, str) or not 1 <= len(name) <= 64 for name in source.datasets):
        raise StoreError(
            "validation_error", "Nombre de dataset no válido", ["datasets: nombre no válido"]
        )
    _check_pack_config(document)
    _reject_shared_calendar(document)
    _check_registry(document["slug"], source)
