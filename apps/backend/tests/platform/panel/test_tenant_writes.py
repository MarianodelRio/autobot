"""Tenant mutations use the audited configuration store."""

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from django.core.cache import cache
from django.db import connections
from pytest_django import Settings

from autobot.ops.models import AuditEvent, OpsAlert, PrivacySuppression
from autobot.runtime.models import (
    Contact,
    Conversation,
    DemoEvent,
    DemoSession,
    InboundEvent,
    MetricEvent,
    Notification,
    OutboundMessage,
    OwnerChangeRequest,
    OwnerDialogState,
    OwnerLink,
)
from autobot.tenancy.models import OwnerBoundedChange, Tenant, TenantDatasetVersion, TenantSecret
from tests.helpers.integration import demo_tenant, tg_tenant, wa_tenant
from tests.platform.panel.conftest import HOST, get, post, step_up
from tests.platform.tenancy.helpers import TG_SECRETS, WA_SECRETS

NOW = datetime(2026, 11, 8, 12, tzinfo=UTC)

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]


@pytest.fixture
def authed_client(authed_client: Any, user: Any) -> Any:
    """These tests exercise actions that need a recent step-up (see test_stepup.py)."""
    assert step_up(authed_client, user).status_code == 200
    return authed_client


def put(client: Any, path: str, data: dict[str, Any]) -> Any:
    return client.put(
        f"/api/panel/{path}", data=json.dumps(data), content_type="application/json", HTTP_HOST=HOST
    )


def test_writes_and_audit(authed_client: Any, tenants: Any) -> None:
    doc = wa_tenant("a")
    tenants(doc)
    created = post(
        authed_client,
        "tenants",
        {
            "pack": "toy",
            "slug": "new",
            "name": "New",
            "timezone": "Europe/Madrid",
            "channel_type": "telegram",
            "config": {},
        },
    )
    assert created.status_code == 200, created.content
    doc["name"] = "Updated"
    published = put(
        authed_client, "tenants/a/document", {"document": doc, "base_version": 1, "comment": "edit"}
    )
    assert published.status_code == 200, published.content
    assert published.json()["version"] == 2
    assert (
        post(authed_client, "tenants/a/rollback", {"version": 1, "comment": "undo"}).status_code
        == 200
    )
    assert post(authed_client, "tenants/a/status", {"action": "pause"}).status_code == 200
    secrets_response = put(authed_client, "tenants/a/secrets", {"secrets": WA_SECRETS})
    assert secrets_response.status_code == 200
    # C10 only re-registers a Telegram webhook; a WhatsApp tenant has none.
    assert secrets_response.json()["telegram_webhook_registered"] is None
    actions = set(
        AuditEvent.objects.using("owner").filter(actor="operator").values_list("action", flat=True)
    )
    assert {
        "tenant.create",
        "tenant.publish",
        "tenant.rollback",
        "tenant.status",
        "tenant.secrets",
    } <= actions


def test_empty_comment_gets_a_default_text(authed_client: Any, tenants: Any) -> None:
    doc = wa_tenant("a")
    tenants(doc)
    doc["name"] = "Updated"
    published = put(
        authed_client, "tenants/a/document", {"document": doc, "base_version": 1, "comment": "  "}
    )
    assert published.status_code == 200, published.content
    event = AuditEvent.objects.using("owner").get(action="tenant.publish")
    assert event.details["comment"] == "Edición desde el panel"


def test_secrets_partial_update_keeps_the_rest(authed_client: Any, tenants: Any) -> None:
    tenants(wa_tenant("a"))
    assert put(authed_client, "tenants/a/secrets", {"secrets": WA_SECRETS}).status_code == 200
    status = get(authed_client, "tenants/a/secrets").json()
    assert all(field["set"] for field in status["fields"])

    changed = {**WA_SECRETS, "app_secret": "new-app-secret-" + "y" * 17}
    only_app_secret = {**{k: "" for k in WA_SECRETS}, "app_secret": changed["app_secret"]}
    assert put(authed_client, "tenants/a/secrets", {"secrets": only_app_secret}).status_code == 200
    from autobot.tenancy.crypto import decrypt
    from autobot.tenancy.models import TenantSecret

    row = TenantSecret.objects.using("owner").get(tenant__slug="a")
    decrypted = decrypt(bytes(row.ciphertext))
    assert decrypted["app_secret"] == changed["app_secret"]
    assert decrypted["access_token"] == WA_SECRETS["access_token"]
    assert decrypted["verify_token"] == WA_SECRETS["verify_token"]


def test_secrets_responses_never_contain_values(authed_client: Any, tenants: Any) -> None:
    tenants(wa_tenant("a"))
    assert put(authed_client, "tenants/a/secrets", {"secrets": WA_SECRETS}).status_code == 200
    body = get(authed_client, "tenants/a/secrets").content.decode()
    for value in WA_SECRETS.values():
        assert value not in body


def test_secrets_all_blank_without_previous_secrets_requires_everything(
    authed_client: Any, tenants: Any
) -> None:
    tenants(wa_tenant("a"), secrets={})
    empty = {k: "" for k in WA_SECRETS}
    response = put(authed_client, "tenants/a/secrets", {"secrets": empty})
    assert response.status_code == 422


def test_secrets_all_blank_with_previous_secrets_changes_nothing(
    authed_client: Any, tenants: Any
) -> None:
    tenants(wa_tenant("a"))
    assert put(authed_client, "tenants/a/secrets", {"secrets": WA_SECRETS}).status_code == 200
    empty = {k: "" for k in WA_SECRETS}
    assert put(authed_client, "tenants/a/secrets", {"secrets": empty}).status_code == 200

    from autobot.tenancy.crypto import decrypt
    from autobot.tenancy.models import TenantSecret

    row = TenantSecret.objects.using("owner").get(tenant__slug="a")
    assert decrypt(bytes(row.ciphertext)) == WA_SECRETS


def test_telegram_webhook_registers_and_audits(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    tenants(tg_tenant())
    settings.PUBLIC_URL = "https://api.example.org/"

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/setWebhook")
        return httpx.Response(200, json={"ok": True, "result": True})

    original = httpx.Client
    monkeypatch.setattr(
        "httpx.Client", lambda **kwargs: original(transport=httpx.MockTransport(handle))
    )
    response = post(authed_client, "tenants/tg/telegram-webhook", {})
    assert response.status_code == 200, response.content
    assert response.json()["url"] == "https://api.example.org/webhooks/telegram/pubtg0000"
    assert AuditEvent.objects.using("owner").filter(action="tenant.webhook_register").exists()


def test_changing_telegram_secrets_reregisters_the_webhook(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    # the old webhook (set with the previous bot_token/webhook_secret) must not
    # stay registered after the panel writes new secrets.
    tenants(tg_tenant())
    settings.PUBLIC_URL = "https://api.example.org/"
    calls: list[tuple[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"ok": True, "result": True})

    _mock_telegram(monkeypatch, handle)
    new_secrets = {"bot_token": "999:new-token", "webhook_secret": "z" * 32}
    response = put(authed_client, "tenants/tg/secrets", {"secrets": new_secrets})
    assert response.status_code == 200, response.content
    assert response.json()["telegram_webhook_registered"] is True
    # Registered on the new bot and with the new secret, not with the ones of the
    # configuration snapshot the request started from.
    [(path, body)] = calls
    assert path == "/bot999:new-token/setWebhook"
    assert body["secret_token"] == "z" * 32
    assert AuditEvent.objects.using("owner").filter(action="tenant.webhook_register").exists()


def test_changing_telegram_secrets_reports_a_failed_reregistration(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    tenants(tg_tenant())
    settings.PUBLIC_URL = "https://api.example.org/"

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"ok": False, "error_code": 401})

    _mock_telegram(monkeypatch, handle)
    new_secrets = {"bot_token": "999:bad-token", "webhook_secret": "z" * 32}
    response = put(authed_client, "tenants/tg/secrets", {"secrets": new_secrets})
    # The secrets are still saved even though the webhook could not be re-registered.
    assert response.status_code == 200, response.content
    assert response.json()["telegram_webhook_registered"] is False
    assert new_secrets["bot_token"] not in response.content.decode()


def test_telegram_webhook_requires_a_telegram_channel(authed_client: Any, tenants: Any) -> None:
    tenants(wa_tenant("a"))
    assert post(authed_client, "tenants/a/telegram-webhook", {}).status_code == 400


def test_telegram_webhook_failure_returns_502_without_the_token(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    tenants(tg_tenant())
    settings.PUBLIC_URL = "https://api.example.org/"

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"ok": False, "error_code": 401})

    original = httpx.Client
    monkeypatch.setattr(
        "httpx.Client", lambda **kwargs: original(transport=httpx.MockTransport(handle))
    )
    response = post(authed_client, "tenants/tg/telegram-webhook", {})
    assert response.status_code == 502
    assert TG_SECRETS["bot_token"] not in response.content.decode()


def _mock_telegram(monkeypatch: pytest.MonkeyPatch, handle: Any) -> None:
    original = httpx.Client
    monkeypatch.setattr(
        "httpx.Client", lambda **kwargs: original(transport=httpx.MockTransport(handle))
    )


def test_telegram_webhook_status_compares_the_registered_url(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    tenants(tg_tenant())
    settings.PUBLIC_URL = "https://api.example.org/"
    current = {"url": "https://api.example.org/webhooks/telegram/pubtg0000"}

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/getWebhookInfo")
        return httpx.Response(
            200, json={"ok": True, "result": {**current, "last_error_message": "https://s/SECRET"}}
        )

    _mock_telegram(monkeypatch, handle)
    response = get(authed_client, "tenants/tg/telegram-webhook")
    assert response.status_code == 200, response.content
    assert response.json() == {"registered": True}
    current["url"] = ""
    assert get(authed_client, "tenants/tg/telegram-webhook").json() == {"registered": False}
    current["url"] = "https://other.example.org/x"
    assert get(authed_client, "tenants/tg/telegram-webhook").json() == {"registered": False}


def test_telegram_webhook_status_is_unknown_when_it_cannot_be_checked(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    tenants(tg_tenant())
    settings.PUBLIC_URL = "https://api.example.org/"

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"ok": False, "error_code": 401})

    _mock_telegram(monkeypatch, handle)
    response = get(authed_client, "tenants/tg/telegram-webhook")
    assert response.json() == {"registered": None}
    assert TG_SECRETS["bot_token"] not in response.content.decode()


def test_telegram_webhook_status_without_secrets_or_telegram(
    authed_client: Any, tenants: Any, settings: Settings
) -> None:
    settings.PUBLIC_URL = "https://api.example.org/"
    tenants(tg_tenant(), wa_tenant("a"))
    TenantSecret.objects.using("owner").filter(tenant__slug="tg").delete()
    from autobot.tenancy.registry import reset_registry

    reset_registry()
    assert get(authed_client, "tenants/tg/telegram-webhook").json() == {"registered": None}
    assert get(authed_client, "tenants/a/telegram-webhook").status_code == 400


def test_a_tenant_named_notify_uses_its_own_bot_not_the_platform_one(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    settings.PUBLIC_URL = "https://api.example.org/"
    settings.NOTIFY_BOT_TOKEN = "999:NOTIFY-PLATFORM-TOKEN"
    tenants(tg_tenant("notify"))
    urls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(200, json={"ok": True, "result": {"url": ""}})

    _mock_telegram(monkeypatch, handle)
    assert post(authed_client, "tenants/notify/telegram-webhook", {}).status_code == 200
    assert get(authed_client, "tenants/notify/telegram-webhook").status_code == 200
    assert urls
    assert all(TG_SECRETS["bot_token"] in u for u in urls)
    assert not any("NOTIFY-PLATFORM-TOKEN" in u for u in urls)


def test_owner_invite_returns_the_link_once_without_the_code_in_audit(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    tenants(wa_tenant("a"))
    settings.NOTIFY_BOT_TOKEN = "123:NOTIFY-TOKEN"

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "result": {"username": "AvisosBot"}})

    original = httpx.Client
    monkeypatch.setattr(
        "httpx.Client", lambda **kwargs: original(transport=httpx.MockTransport(handle))
    )
    response = post(authed_client, "tenants/a/owner-invite", {})
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["url"].startswith("https://t.me/AvisosBot?start=")
    code = body["url"].rsplit("=", 1)[1]
    event = AuditEvent.objects.using("owner").get(action="tenant.owner_invite")
    assert code not in json.dumps({"summary": event.summary, "details": event.details})


def test_owner_invite_marks_the_tenant_as_pending_until_linked(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    # the ficha must distinguish "no invite yet" from "invited, not yet used".
    tenants(wa_tenant("a"))
    settings.NOTIFY_BOT_TOKEN = "123:NOTIFY-TOKEN"

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "result": {"username": "AvisosBot"}})

    _mock_telegram(monkeypatch, handle)
    assert get(authed_client, "tenants/a").json()["owner_invite_pending"] is False
    post(authed_client, "tenants/a/owner-invite", {})
    assert get(authed_client, "tenants/a").json()["owner_invite_pending"] is True


def test_owner_unlink_cancels_a_pending_invite_without_a_chat(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    tenants(wa_tenant("a"))
    settings.NOTIFY_BOT_TOKEN = "123:NOTIFY-TOKEN"

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "result": {"username": "AvisosBot"}})

    _mock_telegram(monkeypatch, handle)
    post(authed_client, "tenants/a/owner-invite", {})
    response = post(authed_client, "tenants/a/owner-unlink", {})
    assert response.status_code == 200, response.content
    assert response.json()["had_chat"] is False
    assert get(authed_client, "tenants/a").json()["owner_invite_pending"] is False
    assert AuditEvent.objects.using("owner").filter(action="tenant.owner_unlink").exists()


def test_owner_unlink_disconnects_a_linked_chat(authed_client: Any, tenants: Any) -> None:
    from autobot.owner.links import start_link

    tenants(wa_tenant("a"))
    from autobot.tenancy.registry import get_registry

    tenant = get_registry().by_slug["a"]
    from autobot.owner.links import new_invite

    code = new_invite(tenant.id)
    assert start_link(code, 999).status == "linked"
    assert get(authed_client, "tenants/a").json()["owner_linked"] is True
    response = post(authed_client, "tenants/a/owner-unlink", {})
    assert response.json()["had_chat"] is True
    assert get(authed_client, "tenants/a").json()["owner_linked"] is False


def test_delete_rejects_wrong_slug_demo_and_active(authed_client: Any, tenants: Any) -> None:
    tenants(tg_tenant(status="paused"), demo_tenant("demo"), wa_tenant("active"))
    assert post(authed_client, "tenants/tg/delete", {"confirm_slug": "wrong"}).status_code == 400
    assert post(authed_client, "tenants/demo/delete", {"confirm_slug": "demo"}).status_code == 400
    assert (
        post(authed_client, "tenants/active/delete", {"confirm_slug": "active"}).status_code == 409
    )
    assert Tenant.objects.using("owner").count() == 3


def _seed_everything(tenant_id: Any, other_id: Any) -> None:
    """One row of every customer-data table for `tenant_id`, plus a neighbor."""
    for tid in (tenant_id, other_id):
        contact = Contact.objects.using("owner").create(
            tenant_id=tid, channel="main", external_id=f"id-{tid}"
        )
        Conversation.objects.using("owner").create(tenant_id=tid, contact=contact, state={})
        inbound = InboundEvent.objects.using("owner").create(
            tenant_id=tid,
            channel="main",
            kind="message",
            provider_event_id=f"evt-{tid}",
            payload={},
            status="done",
            received_at=NOW,
        )
        OutboundMessage.objects.using("owner").create(
            tenant_id=tid,
            contact=contact,
            channel="main",
            kind="reply",
            idem_key=f"idem-{tid}",
            inbound_event=inbound,
            payload={},
            status="sent",
        )
        Notification.objects.using("owner").create(
            tenant_id=tid, idem_key=f"notif-{tid}", kind="daily", text="x"
        )
        MetricEvent.objects.using("owner").create(
            tenant_id=tid, kind="event", value=1, idem_key=f"metric-{tid}"
        )
        DemoSession.objects.using("owner").create(
            channel="demo_tg", external_id=f"demo-{tid}", tenant_id=tid, selected_at=NOW
        )
        OwnerLink.objects.using("owner").create(tenant_id=tid, chat_id=1, linked_at=NOW)
        OwnerBoundedChange.objects.using("owner").create(
            tenant_id=tid,
            pack="bus",
            action="anular_pueblo",
            target="Villanueva",
            date=NOW.date(),
            reason="x",
            special_id=f"obc-{tid}",
            dataset="timetable",
            path="especiales/obc.yaml",
            dataset_version=1,
        )
        OwnerChangeRequest.objects.using("owner").create(
            tenant_id=tid,
            kind=OwnerChangeRequest.Kind.APPLY,
            pack="bus",
            action="anular_pueblo",
            target="Villanueva",
            date=NOW.date(),
            reason="x",
            special_id=f"ocr-{tid}",
            dataset="timetable",
            path="especiales/ocr.yaml",
            content="resto: sin_servicio\n",
        )
        OwnerDialogState.objects.using("owner").create(
            chat_id=10_000 if tid == tenant_id else 20_000,
            tenant_id=tid,
            pack="bus",
            action_id="bus-anular-pueblo",
            expires_at=NOW,
        )
        TenantDatasetVersion.objects.using("owner").create(
            tenant_id=tid,
            name="timetable",
            version=1,
            files={"a.txt": "x"},
            sha256="0" * 64,
            author="operator",
        )
        OpsAlert.objects.using("owner").create(
            tenant_id=tid, kind=f"kind-{tid}", severity="warning", text="x", first_seen_at=NOW
        )
        AuditEvent.objects.using("owner").create(
            tenant_id=tid, actor="operator", action="test", summary="x", at=NOW
        )
        PrivacySuppression.objects.using("owner").create(
            kind="forget", tenant_id=tid, contact_id=contact.id, channel="main"
        )
        cache.set(f"health:{tid}", {"checked_at": 1})
        cache.set(f"runtime:{tid}:main", {"ok": True})
    DemoEvent.objects.using("owner").create(
        channel="demo_tg", provider_event_id=f"demo-{tenant_id}", payload={}, received_at=NOW
    )
    with connections["owner"].cursor() as cursor:
        cursor.execute(
            "INSERT INTO procrastinate_jobs(task_name, queue_name, status, args, attempts) "
            "VALUES ('send_message', 'outbound', 'todo', %s, 0)",
            [json.dumps({"tenant_id": str(tenant_id)})],
        )


def _stub_telegram_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "result": True})

    original = httpx.Client
    monkeypatch.setattr(
        "httpx.Client", lambda **kwargs: original(transport=httpx.MockTransport(handle))
    )


def test_delete_erases_every_table_and_cache_key_leaving_the_neighbor_intact(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_telegram_ok(monkeypatch)
    tenants(tg_tenant(status="paused"), wa_tenant("other"))
    target = Tenant.objects.using("owner").get(slug="tg")
    other = Tenant.objects.using("owner").get(slug="other")
    tenant_id, other_id = target.id, other.id
    _seed_everything(tenant_id, other_id)

    response = post(authed_client, "tenants/tg/delete", {"confirm_slug": "tg"})
    assert response.status_code == 200, response.content

    with connections["owner"].cursor() as cursor:
        cursor.execute(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'tenant_id'"
        )
        tables = [row[0] for row in cursor.fetchall()]
        assert tables  # sanity: the introspection itself still finds candidates
        for table in tables:
            cursor.execute(f'SELECT count(*) FROM "{table}" WHERE tenant_id = %s', [str(tenant_id)])
            # The suppression ledger keeps one 'purge' row (ids only: the proof, ADR-019).
            expected = 1 if table == "privacy_suppression" else 0
            assert cursor.fetchone()[0] == expected, f"{table} still has rows for the purged tenant"
            cursor.execute(f'SELECT count(*) FROM "{table}" WHERE tenant_id = %s', [str(other_id)])
            assert cursor.fetchone()[0] >= 1, f"{table} lost the neighbor's row"
        cursor.execute(
            "SELECT count(*) FROM procrastinate_jobs WHERE args->>'tenant_id' = %s",
            [str(tenant_id)],
        )
        assert cursor.fetchone()[0] == 0

    assert cache.get(f"health:{tenant_id}") is None
    assert cache.get(f"runtime:{tenant_id}:main") is None
    assert cache.get(f"health:{other_id}") is not None

    assert not Tenant.objects.using("owner").filter(pk=tenant_id).exists()
    assert Tenant.objects.using("owner").filter(pk=other_id).exists()
    purge_events = list(AuditEvent.objects.using("owner").filter(action="tenant.purge"))
    assert len(purge_events) == 1
    assert purge_events[0].tenant_id is None
    assert purge_events[0].details["slug"] == "tg"

    from autobot.tenancy.registry import reset_registry

    reset_registry()
    assert get(authed_client, "tenants/tg").status_code == 404
    # The slug is free again.
    recreated = post(
        authed_client,
        "tenants",
        {
            "pack": "toy",
            "slug": "tg",
            "name": "Recreated",
            "timezone": "Europe/Madrid",
            "channel_type": "telegram",
            "config": {},
        },
    )
    assert recreated.status_code == 200, recreated.content


def test_delete_blocked_by_a_running_job_deletes_nothing(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_telegram_ok(monkeypatch)
    tenants(tg_tenant(status="paused"))
    tenant_id = Tenant.objects.using("owner").get(slug="tg").id
    with connections["owner"].cursor() as cursor:
        cursor.execute(
            "INSERT INTO procrastinate_jobs(task_name, queue_name, status, args, attempts) "
            "VALUES ('send_message', 'outbound', 'doing', %s, 0)",
            [json.dumps({"tenant_id": str(tenant_id)})],
        )
    response = post(authed_client, "tenants/tg/delete", {"confirm_slug": "tg"})
    assert response.status_code == 409, response.content
    assert Tenant.objects.using("owner").filter(pk=tenant_id).exists()
    assert TenantSecret.objects.using("owner").filter(tenant_id=tenant_id).exists()


def test_delete_removes_the_webhook_only_after_the_deletion_committed(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenants(tg_tenant(status="paused"))
    seen: list[tuple[str, bool, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                request.url.path.rsplit("/", 1)[1],
                Tenant.objects.using("owner").filter(slug="tg").exists(),
                request.url.path,
            )
        )
        return httpx.Response(200, json={"ok": True, "result": True})

    _mock_telegram(monkeypatch, handle)
    response = post(authed_client, "tenants/tg/delete", {"confirm_slug": "tg"})
    assert response.status_code == 200, response.content
    assert response.json()["telegram_webhook_removed"] is True
    assert [(m, exists) for m, exists, _ in seen] == [("deleteWebhook", False)]
    assert TG_SECRETS["bot_token"] in seen[0][2]  # secrets captured before the purge


def test_delete_blocked_does_not_touch_the_webhook(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenants(tg_tenant(status="paused"))
    tenant_id = Tenant.objects.using("owner").get(slug="tg").id
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"ok": True, "result": True})

    _mock_telegram(monkeypatch, handle)
    with connections["owner"].cursor() as cursor:
        cursor.execute(
            "INSERT INTO procrastinate_jobs(task_name, queue_name, status, args, attempts) "
            "VALUES ('send_message', 'outbound', 'doing', %s, 0)",
            [json.dumps({"tenant_id": str(tenant_id)})],
        )
    assert post(authed_client, "tenants/tg/delete", {"confirm_slug": "tg"}).status_code == 409
    assert calls == []


def test_delete_continues_when_telegram_refuses_the_webhook_removal(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenants(tg_tenant(status="paused"))

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"ok": False, "error_code": 401})

    original = httpx.Client
    monkeypatch.setattr(
        "httpx.Client", lambda **kwargs: original(transport=httpx.MockTransport(handle))
    )
    response = post(authed_client, "tenants/tg/delete", {"confirm_slug": "tg"})
    assert response.status_code == 200, response.content
    assert response.json()["telegram_webhook_removed"] is False
    assert not Tenant.objects.using("owner").exists()


def test_delete_locks_pending_jobs_so_workers_cannot_start_them(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_telegram_ok(monkeypatch)
    tenants(tg_tenant(status="paused"))
    tenant_id = Tenant.objects.using("owner").get(slug="tg").id
    statements: list[str] = []
    from django.test.utils import CaptureQueriesContext

    with connections["owner"].cursor() as cursor:
        cursor.execute(
            "INSERT INTO procrastinate_jobs(task_name, queue_name, status, args, attempts) "
            "VALUES ('send_message', 'outbound', 'todo', %s, 0)",
            [json.dumps({"tenant_id": str(tenant_id)})],
        )
    with CaptureQueriesContext(connections["owner"]) as queries:
        response = post(authed_client, "tenants/tg/delete", {"confirm_slug": "tg"})
    assert response.status_code == 200, response.content
    statements = [q["sql"] for q in queries.captured_queries]
    assert any("FROM procrastinate_jobs" in q and "FOR UPDATE" in q for q in statements)


def test_delete_rolls_back_everything_on_audit_failure(
    authed_client: Any, tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_telegram_ok(monkeypatch)
    tenants(tg_tenant(status="paused"))
    tenant_id = Tenant.objects.using("owner").get(slug="tg").id

    def fail(**kwargs: Any) -> None:
        raise RuntimeError("audit unavailable")

    cache.set(f"health:{tenant_id}", {"checked_at": 1})
    monkeypatch.setattr("autobot.runtime.privacy.record", fail)
    with pytest.raises(RuntimeError):
        post(authed_client, "tenants/tg/delete", {"confirm_slug": "tg"})
    assert cache.get(f"health:{tenant_id}") is not None  # a rollback keeps the cache
    assert Tenant.objects.using("owner").filter(pk=tenant_id).exists()
    assert TenantSecret.objects.using("owner").filter(tenant_id=tenant_id).exists()


def test_rejections(authed_client: Any, tenants: Any) -> None:
    doc = wa_tenant("a")
    tenants(doc, demo_tenant("demo"))
    conflict = put(
        authed_client, "tenants/a/document", {"document": doc, "base_version": 999, "comment": ""}
    )
    assert conflict.status_code == 409
    assert post(authed_client, "tenants/a/status", {"action": "offboard"}).status_code == 400
    assert put(authed_client, "tenants/demo/secrets", {"secrets": WA_SECRETS}).status_code == 400
    doc["timezone"] = "sensitive-invalid-value"
    invalid = put(
        authed_client, "tenants/a/document", {"document": doc, "base_version": 1, "comment": ""}
    )
    assert invalid.status_code == 422
    assert invalid.json()["details"]
    assert "sensitive-invalid-value" not in invalid.content.decode()
