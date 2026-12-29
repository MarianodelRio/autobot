"""Activation checks run outside transactions and require main-channel activity."""

from typing import Any
from uuid import uuid7

import pytest
from django.db import connections
from django.utils import timezone

from autobot.ops import health
from autobot.runtime.models import InboundEvent, OwnerLink
from autobot.tenancy import activation, store
from autobot.tenancy.registry import get_registry
from packs.salon.pack import pack as salon_pack
from tests.helpers.integration import tg_tenant, wa_tenant
from tests.platform.tenancy.helpers import PACKS, TG_SECRETS, WA_SECRETS

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner"])


@pytest.fixture(autouse=True)
def packs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("packs.registry.PACKS", PACKS)


LEGAL: dict[str, Any] = {
    "privacy": {"policy_url": "https://example.invalid/privacidad"},
}


def create(doc: dict[str, Any], secrets: dict[str, str]) -> None:
    store.create_tenant(document=doc, secrets=secrets, actor="test", comment="Initial")


def inbound(doc: dict[str, Any], channel: str = "main") -> None:
    InboundEvent.objects.using("owner").create(
        tenant_id=doc["id"],
        id=uuid7(),
        channel=channel,
        provider_event_id=str(uuid7()),
        kind="message",
        payload={},
        received_at=timezone.now(),
    )


def test_checklist_and_activation_have_no_external_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc = tg_tenant(**LEGAL)
    create(doc, TG_SECRETS)
    calls = []

    def check(tenant: Any) -> list[health.Issue]:
        assert not connections["owner"].in_atomic_block
        assert not connections["default"].in_atomic_block
        calls.append(tenant.id)
        return []

    monkeypatch.setattr(health, "tenant_health", check)
    result = activation.checklist("tg")
    assert result.blocking == ["tester"]
    inbound(doc, "demo_tg")
    assert activation.checklist("tg").blocking == ["tester"]
    inbound(doc)
    result = activation.checklist("tg")
    assert result.blocking == []
    assert not next(item for item in result.items if item.key == "owner").ok
    OwnerLink.objects.using("owner").create(tenant_id=doc["id"], chat_id=123)
    assert all(item.ok for item in activation.checklist("tg").items)
    assert store.change_status("tg", action="activate", actor="user", confirm_slug="tg") == 2
    assert len(calls) == 5


def test_whatsapp_templates_and_red_health_block(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = wa_tenant(**LEGAL)
    doc["channel"]["display_phone"] = "+34600000000"
    create(doc, WA_SECRETS)
    inbound(doc)
    monkeypatch.setattr(
        health, "tenant_health", lambda tenant: [health.Issue("templates", "Missing")]
    )
    assert activation.checklist("wa").blocking == ["templates"]
    monkeypatch.setattr(
        health, "tenant_health", lambda tenant: [health.Issue("auth", "Denied", "🔴")]
    )
    assert activation.checklist("wa").blocking == ["health", "templates"]
    monkeypatch.setattr(
        health,
        "tenant_health",
        lambda tenant: [health.Issue("whatsapp_unavailable", "Meta down", "🔴")],
    )
    assert activation.checklist("wa").blocking == ["health", "templates"]
    monkeypatch.setattr(
        health,
        "tenant_health",
        lambda tenant: [health.Issue("main:calendar_read_only", "Solo lectura", "🔴")],
    )
    assert activation.checklist("wa").blocking == ["health"]
    monkeypatch.setattr(
        health,
        "tenant_health",
        lambda tenant: [health.Issue("main:calendar_timezone_mismatch", "Zona distinta", "🟡")],
    )
    assert activation.checklist("wa").blocking == []
    monkeypatch.setattr(
        health, "tenant_health", lambda tenant: [health.Issue("auth", "Denied", "🔴")]
    )
    with pytest.raises(store.StoreError):
        store.change_status("wa", action="activate", actor="user", confirm_slug="wa")


def test_salon_without_active_notices_does_not_need_templates(
    salon_setup: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-03: con los dos avisos apagados, templates no bloquea aunque la salud falle con
    `auth`; ese fallo sigue bloqueando `health`, que es donde ya se ve."""
    setup, _ = salon_setup
    tenant = setup(**LEGAL)
    monkeypatch.setattr(health, "tenant_health", lambda t: [health.Issue("auth", "Denied", "🔴")])
    result = activation.checklist(tenant.slug)
    items = {item.key: item for item in result.items}
    assert items["templates"].ok
    assert not items["health"].ok
    assert "templates" not in result.blocking
    assert "health" in result.blocking


def test_salon_with_reminders_blocks_on_an_unapproved_template(
    salon_setup: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup, _ = salon_setup
    tenant = setup(config={"reminders_enabled": True}, **LEGAL)
    monkeypatch.setattr(
        health, "tenant_health", lambda t: [health.Issue("templates", "Missing", "🔴")]
    )
    assert "templates" in activation.checklist(tenant.slug).blocking


def test_degraded_tenant_never_passes_templates(
    tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un negocio degradado (sin pack cargado) nunca da `templates` por bueno, aunque la
    salud no reporte ningún problema de plantillas."""
    monkeypatch.setattr("packs.registry.PACKS", {**PACKS, "salon": salon_pack})
    doc = wa_tenant(pack="salon", config={"services": {}}, **LEGAL)
    doc["channel"]["display_phone"] = "+34600000000"
    tenants(doc)
    tenant = get_registry().by_slug[doc["slug"]]
    assert tenant.is_degraded and tenant.pack is None
    monkeypatch.setattr(health, "tenant_health", lambda t: [])
    result = activation.checklist(tenant.slug)
    assert not next(item for item in result.items if item.key == "templates").ok
    # A degraded tenant's cached result must cover no template (never "every one"),
    # so fixing its config does not let a stale, unchecked result pass as "ok".
    snapshot = health.read_snapshot(tenant.id)
    assert snapshot is not None and snapshot.covered == frozenset()


def test_wa_channel_without_display_phone_blocks_activation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # `complete` alone (app/waba/phone_number_id) leaves no public link and no
    # QR without `display_phone`; the checklist must not call that "ok".
    doc = wa_tenant(**LEGAL)
    create(doc, WA_SECRETS)
    inbound(doc)
    monkeypatch.setattr(health, "tenant_health", lambda tenant: [])
    assert "channel" in activation.checklist("wa").blocking


def test_an_ignored_message_from_a_stranger_does_not_count_as_a_tester(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # During onboarding, a non-tester's message is saved as `ignored`
    # (runtime.inbound), never answered; it must not satisfy "tester".
    doc = tg_tenant(**LEGAL)
    create(doc, TG_SECRETS)
    InboundEvent.objects.using("owner").create(
        tenant_id=doc["id"],
        id=uuid7(),
        channel="main",
        provider_event_id=str(uuid7()),
        kind="message",
        status=InboundEvent.Status.IGNORED,
        payload={},
        received_at=timezone.now(),
    )
    monkeypatch.setattr(health, "tenant_health", lambda tenant: [])
    assert "tester" in activation.checklist("tg").blocking
    inbound(doc)
    assert "tester" not in activation.checklist("tg").blocking


def test_activation_rechecks_state_after_provider_call(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = tg_tenant(**LEGAL)
    create(doc, TG_SECRETS)
    inbound(doc)

    def check(tenant: Any) -> list[health.Issue]:
        store.change_status("tg", action="offboard", actor="other", confirm_slug="tg")
        return []

    monkeypatch.setattr(health, "tenant_health", check)
    with pytest.raises(store.StoreError) as error:
        store.change_status("tg", action="activate", actor="user", confirm_slug="tg")
    assert error.value.code == "invalid_status"


def test_a_missing_privacy_policy_does_not_block_activation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health, "tenant_health", lambda tenant: [])
    doc = tg_tenant()
    create(doc, TG_SECRETS)
    inbound(doc)
    # Still listed as pending, so the operator sees it.
    result = activation.checklist("tg")
    assert not next(item for item in result.items if item.key == "privacy").ok
    assert result.blocking == []
    store.change_status("tg", action="activate", actor="user", confirm_slug="tg")
    # An empty `privacy` block does not count as done: the notice links the policy.
    other = tg_tenant("tg2", privacy={})
    create(other, TG_SECRETS)
    inbound(other)
    result = activation.checklist("tg2")
    assert not next(item for item in result.items if item.key == "privacy").ok
    assert result.blocking == []
    # With the policy link (and no `support` any more, ADR-028) nothing is pending.
    ready = tg_tenant("tg3", **LEGAL)
    create(ready, TG_SECRETS)
    inbound(ready)
    result = activation.checklist("tg3")
    assert next(item for item in result.items if item.key == "privacy").ok
    assert result.blocking == []
