"""Configuration mutations are versioned, serialized, validated and audited atomically."""

import copy
from typing import Any
from uuid import uuid7

import pytest
from django.utils import timezone

from autobot.ops import audit
from autobot.ops.models import AuditEvent
from autobot.tenancy import activation, store
from autobot.tenancy.crypto import decrypt
from autobot.tenancy.models import (
    ConfigRevision,
    Tenant,
    TenantDatasetVersion,
    TenantDocumentVersion,
    TenantSecret,
)
from autobot.tenancy.registry import load_registry, source_from_dir
from autobot.tenancy.store import validate
from packs.registry import PACKS as REGISTERED
from tests.helpers.integration import tg_tenant, wa_tenant
from tests.platform.tenancy.helpers import PACKS, TG_SECRETS

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner"])


@pytest.fixture(autouse=True)
def packs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("packs.registry.PACKS", PACKS | REGISTERED)


def create(doc: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
    doc = doc or tg_tenant()
    store.create_tenant(document=doc, actor="test", comment="Initial", **kwargs)
    return doc


def current(slug: str = "tg") -> TenantDocumentVersion:
    return TenantDocumentVersion.objects.using("owner").filter(tenant__slug=slug).latest("version")


def revision() -> int:
    return ConfigRevision.objects.using("owner").get(pk=1).revision


def test_create_publish_rollback_and_state() -> None:
    create()
    assert current().version == revision() == 1
    assert Tenant.objects.using("owner").get(slug="tg").status == "onboarding"
    doc = copy.deepcopy(current().document)
    doc["config"] = {"greeting": "Buenas"}
    assert store.publish("tg", document=doc, base_version=1, actor="user", comment="Greeting") == 2
    assert current().document["config"] == {"greeting": "Buenas"}
    assert revision() == 2
    with pytest.raises(store.StoreError) as conflict:
        store.publish("tg", document=doc, base_version=1, actor="user", comment="stale")
    assert conflict.value.code == "conflict" and revision() == 2
    assert store.rollback("tg", version=1, actor="user", comment="Undo") == 3
    assert current().document["config"] == {}
    events = list(AuditEvent.objects.using("owner").order_by("at"))
    assert [event.action for event in events] == [
        "tenant.create",
        "tenant.publish",
        "tenant.rollback",
    ]
    assert events[-1].details["version"] == revision() == 3


@pytest.mark.parametrize("path", store.IDENTITY)
def test_publish_protects_identity(path: tuple[str, ...]) -> None:
    create()
    doc = copy.deepcopy(current().document)
    if len(path) == 1:
        doc[path[0]] = {
            "id": str(uuid7()),
            "slug": "new-slug",
            "pack": "other",
            "status": "paused",
        }[path[0]]
    elif path[-1] == "type":
        doc["channel"] = {"type": "whatsapp", "public_id": doc["channel"]["public_id"]}
    else:
        doc["channel"]["public_id"] = "differentpublic"
    with pytest.raises(store.StoreError) as error:
        store.publish("tg", document=doc, base_version=1, actor="user", comment="Forbidden")
    assert error.value.code == "forbidden_change"
    assert current().version == revision() == 1


def test_validation_errors_do_not_echo_values() -> None:
    create()
    for changes, field in (
        ({"config": {"colors": "private-value"}}, "config.colors"),
        ({"timezone": "private-value"}, "timezone"),
    ):
        doc = current().document | changes
        with pytest.raises(store.StoreError) as error:
            store.publish("tg", document=doc, base_version=1, actor="user", comment="Bad")
        assert error.value.code == "validation_error"
        assert field in str(error.value.details)
        assert "private-value" not in str(error.value) + str(error.value.details)
    assert revision() == 1


def test_validation_errors_are_readable_in_spanish() -> None:
    # The pydantic error type is never shown raw.
    create()
    doc = current().document | {"config": {"colors": "private-value"}}
    with pytest.raises(store.StoreError) as error:
        store.publish("tg", document=doc, base_version=1, actor="user", comment="Bad")
    details = error.value.details
    assert any("debe ser una lista" in d for d in details)
    assert not any("list_type" in d for d in details)


def test_degraded_tenant_surfaces_its_real_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    """A dataset/config mismatch (e.g. a `bus` town missing from its timetable)
    must say why, not a generic "datos no válidos"."""
    import dataclasses

    from tests.fixtures.toy_pack import pack as toy

    def boom(info: Any, config: Any, path: Any) -> None:
        raise RuntimeError("[DATOS] start_menu_towns: 'Nowhere' no es una localidad conocida")

    broken = dataclasses.replace(toy.pack, load_data=boom)
    monkeypatch.setattr("packs.registry.PACKS", PACKS | {"toy": broken})
    doc = tg_tenant("tg")
    with pytest.raises(store.StoreError) as error:
        # A dataset is passed (a pack that declares load_data requires one);
        # its content does not matter, `boom` rejects it regardless.
        store.create_tenant(document=doc, datasets={"any": {}}, actor="user", comment="Create")
    assert any("Nowhere" in detail for detail in error.value.details)


def test_repeated_public_id_is_rejected_without_partial_rows() -> None:
    first = create()
    second = tg_tenant("second")
    second["channel"]["public_id"] = first["channel"]["public_id"]
    with pytest.raises(store.StoreError) as error:
        create(second)
    assert error.value.code == "validation_error"
    assert "public_id" in str(error.value.details)
    assert not Tenant.objects.using("owner").filter(slug="second").exists()
    assert revision() == 1


def test_existing_mirror_is_adopted_but_existing_versions_conflict() -> None:
    doc = tg_tenant()
    Tenant.objects.using("owner").create(
        id=doc["id"],
        slug=doc["slug"],
        name=doc["name"],
        pack=doc["pack"],
        status="active",
        timezone=doc["timezone"],
        synced_at=timezone.now(),
    )
    create(doc, keep_status=True)
    assert Tenant.objects.using("owner").get().status == "active"
    with pytest.raises(store.StoreError) as error:
        create(doc)
    assert error.value.code == "conflict"
    assert Tenant.objects.using("owner").count() == 1


def test_initial_secret_is_encrypted_and_audited_by_field_names() -> None:
    create(secrets=TG_SECRETS)
    secret = TenantSecret.objects.using("owner").get()
    assert decrypt(bytes(secret.ciphertext)) == TG_SECRETS
    event = AuditEvent.objects.using("owner").get(action="tenant.secrets")
    assert event.details == {"fields": sorted(TG_SECRETS)}
    assert not any(value in str(event.details) for value in TG_SECRETS.values())
    # Partial substitution: a field left out keeps its current, decrypted value.
    store.set_secrets("tg", secrets={"bot_token": "new-private"}, actor="user")
    secret.refresh_from_db(using="owner")
    assert decrypt(bytes(secret.ciphertext)) == {**TG_SECRETS, "bot_token": "new-private"}
    assert revision() == 2


def test_bus_creation_requires_a_dataset_choice() -> None:
    # A pack with load_data (bus's timetable) must not silently inherit the
    # demo template's dataset; the caller must choose one explicitly (ADR-013).
    pack = REGISTERED["bus"]
    assert pack.template is not None
    template = source_from_dir(pack.template)
    doc = tg_tenant("bus", pack="bus", config=template.document["config"])
    with pytest.raises(store.StoreError) as error:
        create(doc)
    assert error.value.code == "bad_request"
    assert not Tenant.objects.using("owner").filter(slug="bus").exists()


def test_bus_creation_with_an_explicit_dataset() -> None:
    pack = REGISTERED["bus"]
    assert pack.template is not None
    template = source_from_dir(pack.template)
    doc = tg_tenant("bus", pack="bus", config=template.document["config"])
    create(doc, datasets=template.datasets)
    rows = TenantDatasetVersion.objects.using("owner").filter(tenant__slug="bus")
    assert rows.count() == 1
    row = rows.get()
    assert row.name == "timetable" and row.files == template.datasets["timetable"]
    assert store.import_dataset("bus", "timetable", row.files, actor="user", comment="Same") is None
    assert revision() == 1
    with pytest.raises(store.StoreError) as error:
        store.import_dataset("bus", "timetable", {"../escape": "bad"}, actor="user", comment="Bad")
    assert error.value.code == "validation_error"
    assert revision() == 1 and rows.count() == 1
    files = dict(row.files)
    files["note.txt"] = "A harmless extra file"
    assert store.import_dataset("bus", "timetable", files, actor="user", comment="Note") == 2
    assert revision() == 2


def test_status_transitions_and_rollback_keep_current_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create()
    with pytest.raises(store.StoreError):
        store.change_status("tg", action="activate", actor="user")
    monkeypatch.setattr(
        activation,
        "checklist",
        lambda slug: activation.Checklist([activation.Item("x", "x", False, True, "")]),
    )
    with pytest.raises(store.StoreError):
        store.change_status("tg", action="activate", confirm_slug="tg", actor="user")
    monkeypatch.setattr(activation, "checklist", lambda slug: activation.Checklist([]))
    assert store.change_status("tg", action="activate", confirm_slug="tg", actor="user") == 2
    assert store.change_status("tg", action="pause", actor="user") == 3
    assert store.rollback("tg", version=1, actor="user", comment="Keep paused") == 4
    assert current().document["status"] == "paused"
    assert store.change_status("tg", action="resume", actor="user") == 5
    with pytest.raises(store.StoreError):
        store.change_status("tg", action="offboard", actor="user")
    assert store.change_status("tg", action="offboard", confirm_slug="tg", actor="user") == 6
    assert current().document["status"] == "offboarded"
    with pytest.raises(store.StoreError) as error:
        store.change_status("tg", action="resume", actor="user")
    assert error.value.code == "invalid_status"
    assert revision() == 6


def test_pause_is_never_blocked_by_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tenant degraded for a reason unrelated to pausing (or even a plain
    validation bug) must still be pausable — only "pause" skips revalidating the whole
    configuration; the other transitions still validate as before."""
    create()
    monkeypatch.setattr(activation, "checklist", lambda slug: activation.Checklist([]))
    store.change_status("tg", action="activate", confirm_slug="tg", actor="user")

    def boom(*args: Any, **kwargs: Any) -> None:
        raise store.StoreError("validation_error", "La configuración no es válida", [])

    monkeypatch.setattr(validate, "validate_candidate", boom)
    assert store.change_status("tg", action="pause", actor="user") == 3
    assert current().document["status"] == "paused"
    # Offboarding is the way out for a broken tenant too: it does not revalidate.
    assert store.change_status("tg", action="offboard", confirm_slug="tg", actor="user") == 4
    assert current().document["status"] == "offboarded"


def test_demo_rejects_secrets_and_can_be_offboarded() -> None:
    doc = store.new_document(
        pack="toy",
        slug="demo",
        name="Demo",
        timezone="UTC",
        channel_type=None,
        demo_description="Try",
        config={},
    )
    create(doc)
    with pytest.raises(store.StoreError) as error:
        store.set_secrets("demo", secrets=TG_SECRETS, actor="user")
    assert error.value.code == "bad_request"
    store.change_status("demo", action="offboard", confirm_slug="demo", actor="user")
    assert current("demo").document["status"] == "offboarded"


def test_audit_failure_rolls_back_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(**kwargs: Any) -> None:
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(audit, "record", fail)
    with pytest.raises(RuntimeError):
        create()
    assert not Tenant.objects.using("owner").exists()
    assert not TenantDocumentVersion.objects.using("owner").exists()
    assert revision() == 0


def test_new_documents_have_independent_ids_and_blank_channel_ids() -> None:
    args: Any = dict(
        pack="toy",
        slug="new",
        name="New",
        timezone="UTC",
        channel_type="whatsapp",
        demo_description=None,
        config={},
    )
    first, second = store.new_document(**args), store.new_document(**args)
    assert first["id"] != second["id"]
    assert first["channel"]["public_id"] != second["channel"]["public_id"]
    assert len(first["channel"]["public_id"]) == 16
    assert first["channel"]["phone_number_id"] is None
    assert first["status"] == "onboarding"


def test_new_document_defaults_to_every_owner_notice_of_the_pack() -> None:
    # A dueño who links their chat right after onboarding must receive
    # something; without this, owner.notify stayed empty forever.
    doc = store.new_document(
        pack="salon",
        slug="new-salon",
        name="New",
        timezone="Europe/Madrid",
        channel_type="telegram",
        demo_description=None,
        config={},
    )
    assert doc["owner"]["notify"] == [
        "booking_created",
        "booking_cancelled",
        "booking_moved",
        "move_cancel_failed",
    ]
    assert doc["owner"]["summary_monthly"] is True


def test_slug_conflict_and_nontext_dataset_roll_back() -> None:
    create()
    with pytest.raises(store.StoreError) as error:
        create(tg_tenant())
    assert error.value.code == "conflict"
    with pytest.raises(store.StoreError) as error:
        store.import_dataset("tg", "rows", {"a": b"private-value"}, actor="user", comment="Bad")  # type: ignore[dict-item]
    assert error.value.code == "validation_error"
    assert "private-value" not in str(error.value.details)
    assert revision() == 1


def test_rollback_restores_only_content_and_keeps_channel_testers_and_owner() -> None:
    """A rollback to a version from before WhatsApp was connected must not disconnect
    the number (nor drop testers or the owner's notices)."""
    doc = tg_tenant("wa-rb")
    doc["channel"] = {
        "type": "whatsapp",
        "public_id": "pubwarb00000000",
        "app_id": None,
        "waba_id": None,
        "phone_number_id": None,
    }
    doc["testers"] = {"main": []}
    doc["owner"] = {"notify": [], "summary_monthly": False}
    create(doc)
    new = copy.deepcopy(current("wa-rb").document)
    new["name"] = "Renamed"
    new["config"] = {"greeting": "Buenas"}
    new["channel"].update(
        app_id="111", waba_id="222", phone_number_id="333", display_phone="34600111222"
    )
    new["channel"]["monthly_alert_threshold"] = 99
    new["testers"] = {"main": ["34600000009"]}
    new["owner"] = {"notify": ["x"], "summary_monthly": True}
    store.publish("wa-rb", document=new, base_version=1, actor="user", comment="Connect")
    store.rollback("wa-rb", version=1, actor="user", comment="Undo")
    restored = current("wa-rb").document
    assert restored["name"] == doc["name"] and restored["config"] == doc["config"]
    assert restored["channel"] == new["channel"]
    assert restored["testers"] == new["testers"]
    assert restored["owner"] == new["owner"]
    assert restored["status"] == new["status"] and restored["id"] == new["id"]


def test_import_source_keeps_dataset_origin_and_export_writes_it(tmp_path: Any) -> None:
    from autobot.tenancy import archive

    pack = REGISTERED["bus"]
    assert pack.template is not None
    template = source_from_dir(pack.template)
    doc = tg_tenant("bus", pack="bus", config=template.document["config"])
    origin = ("linea-cordoba", 3, "a" * 64)
    create(doc, datasets=template.datasets, dataset_origins={"timetable": origin})
    source = archive.current("bus")
    assert source.dataset_origins == {"timetable": origin}
    archive.write_source(tmp_path, source)
    reread = archive.read_source(tmp_path, None)
    assert reread.dataset_origins == {"timetable": origin}
    # A changed dataset arriving by import carries its origin into the new version.
    files = {**reread.datasets["timetable"], "note.txt": "x"}
    other = ("otra", 1, "b" * 64)
    from dataclasses import replace

    store.import_source(
        replace(reread, datasets={"timetable": files}, dataset_origins={"timetable": other}),
        actor="user",
        comment="re-import",
    )
    row = TenantDatasetVersion.objects.using("owner").filter(tenant__slug="bus").latest("version")
    assert (row.source_name, row.source_version, row.source_sha) == other


def _salon_doc(slug: str, calendar_id: str) -> dict[str, Any]:
    pack = REGISTERED["salon"]
    assert pack.template is not None
    config = copy.deepcopy(source_from_dir(pack.template).document["config"])
    config["calendar_id"] = calendar_id
    return tg_tenant(slug, pack="salon", config=config)


def test_two_businesses_cannot_share_a_calendar() -> None:
    create(_salon_doc("sala", "shared@group.calendar.google.com"))
    with pytest.raises(store.StoreError) as error:
        create(_salon_doc("salb", " SHARED@group.calendar.google.com "))
    assert error.value.code == "validation_error"
    assert error.value.details == ["config.calendar_id: ya lo usa otro negocio"]
    assert not Tenant.objects.using("owner").filter(slug="salb").exists()
    create(_salon_doc("salc", "other@group.calendar.google.com"))
    # Publishing the same tenant again with its own calendar is fine.
    doc = copy.deepcopy(current("sala").document)
    doc["name"] = "Otra"
    store.publish("sala", document=doc, base_version=1, actor="user", comment="own")


def test_offboarded_business_releases_its_calendar() -> None:
    create(_salon_doc("sala", "shared@group.calendar.google.com"))
    store.change_status("sala", action="offboard", confirm_slug="sala", actor="user")
    create(_salon_doc("salb", "shared@group.calendar.google.com"))


# ── rules between businesses: only the one that changes is validated ───────────


def _offboard(slug: str) -> None:
    store.change_status(slug, action="offboard", confirm_slug=slug, actor="user")


def test_a_repeated_phone_number_id_is_rejected_with_its_error() -> None:
    first = wa_tenant("wa1")
    first["channel"]["phone_number_id"] = "555000111"
    create(first)
    second = wa_tenant("wa2")
    second["channel"]["phone_number_id"] = "555000111"
    with pytest.raises(store.StoreError) as error:
        create(second)
    assert error.value.code == "validation_error"
    assert error.value.details == ["phone_number_id: valor repetido"]
    assert not Tenant.objects.using("owner").filter(slug="wa2").exists()


def test_a_repeated_public_id_and_phone_number_id_report_both_in_order() -> None:
    first = wa_tenant("wa1")
    first["channel"]["phone_number_id"] = "555000111"
    create(first)
    second = wa_tenant("wa2")
    second["channel"]["public_id"] = first["channel"]["public_id"]
    second["channel"]["phone_number_id"] = "555000111"
    with pytest.raises(store.StoreError) as error:
        create(second)
    assert error.value.details == ["public_id: valor repetido", "phone_number_id: valor repetido"]


def test_an_offboarded_business_keeps_its_public_id_and_number_reserved() -> None:
    first = wa_tenant("wa1")
    first["channel"]["phone_number_id"] = "555000111"
    create(first)
    _offboard("wa1")
    same_public = wa_tenant("wa2")
    same_public["channel"]["public_id"] = first["channel"]["public_id"]
    with pytest.raises(store.StoreError) as public_error:
        create(same_public)
    assert public_error.value.details == ["public_id: valor repetido"]
    same_phone = wa_tenant("wa3")
    same_phone["channel"]["phone_number_id"] = "555000111"
    with pytest.raises(store.StoreError) as phone_error:
        create(same_phone)
    assert phone_error.value.details == ["phone_number_id: valor repetido"]


def test_the_same_public_id_on_another_channel_type_is_still_repeated() -> None:
    first = create(wa_tenant("wa1"))
    other = tg_tenant("tg2")
    other["channel"]["public_id"] = first["channel"]["public_id"]
    with pytest.raises(store.StoreError) as error:
        create(other)
    assert error.value.details == ["public_id: valor repetido"]


def test_a_calendar_taken_by_another_business_is_rejected_when_publishing_too() -> None:
    create(_salon_doc("sala", "shared@group.calendar.google.com"))
    create(_salon_doc("salb", "free@group.calendar.google.com"))
    doc = copy.deepcopy(current("salb").document)
    doc["config"]["calendar_id"] = "Shared@Group.Calendar.Google.com"
    with pytest.raises(store.StoreError) as error:
        store.publish("salb", document=doc, base_version=1, actor="user", comment="steal")
    assert error.value.details == ["config.calendar_id: ya lo usa otro negocio"]
    assert current("salb").version == 1


def test_an_offboarded_business_cannot_be_blocked_by_the_calendar_of_another() -> None:
    """The calendar rule ignores an offboarded business on either side."""
    create(_salon_doc("sala", "shared@group.calendar.google.com"))
    _offboard("sala")
    create(_salon_doc("salb", "shared@group.calendar.google.com"))
    # Bringing the offboarded one back is not a publish: it stays offboarded and valid.
    doc = copy.deepcopy(current("sala").document)
    doc["name"] = "Renombrada"
    store.publish("sala", document=doc, base_version=2, actor="user", comment="rename")


def test_an_already_broken_business_does_not_stop_saving_another() -> None:
    create()
    create(tg_tenant("other"))
    # Another business whose document no longer validates, and one whose config is bad.
    broken = TenantDocumentVersion.objects.using("owner").get(tenant__slug="other")
    document = copy.deepcopy(broken.document)
    document["config"] = {"unknown_key": 1}
    TenantDocumentVersion.objects.using("owner").filter(pk=broken.pk).update(document=document)
    doc = copy.deepcopy(current().document)
    doc["config"] = {"greeting": "Hola"}
    assert store.publish("tg", document=doc, base_version=1, actor="user", comment="ok") == 2
    # And a business whose document is not even a valid tenant leaves its keys free.
    TenantDocumentVersion.objects.using("owner").filter(pk=broken.pk).update(
        document={
            "slug": "other",
            "id": str(broken.tenant_id),
            "channel": {"public_id": "pubfreed00000000"},
        }
    )
    free = tg_tenant("third")
    free["channel"]["public_id"] = "pubfreed00000000"
    create(free)


def test_validating_a_save_does_not_read_the_other_businesses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other tenants' datasets and secrets are never read nor decrypted, and no pack
    loads their data, however many there are."""
    for slug in ("a", "b", "c"):
        create(tg_tenant(slug), secrets=TG_SECRETS)
    loaded: list[str] = []

    def spy(sources: Any, packs: Any) -> Any:
        loaded.extend(source.name for source in sources)
        return load_registry(sources, packs)

    monkeypatch.setattr(validate, "load_registry", spy)
    monkeypatch.setattr(
        validate, "current_sources", lambda *a, **k: pytest.fail("every tenant was read")
    )
    doc = copy.deepcopy(current("b").document)
    doc["name"] = "Otro nombre"
    store.publish("b", document=doc, base_version=1, actor="user", comment="rename")
    assert loaded == ["b"]
