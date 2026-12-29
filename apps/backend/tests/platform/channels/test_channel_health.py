"""Health adapters use only mocked HTTP and never expose provider response text."""

from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from django.db import connections
from django.utils import timezone

from autobot.ops import health
from autobot.tenancy.registry import get_registry
from autobot.tenancy.schema import WhatsAppChannel, WhatsAppSecrets
from core.pack import HealthIssue
from core.proactive import TemplateSpec
from tests.helpers.integration import wa_tenant

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]


@pytest.fixture
def responses(monkeypatch: Any) -> Any:
    original = httpx.Client

    def setup(*answers: Any) -> list[httpx.Request]:
        queue = list(answers)
        requests = []

        def handler(request: httpx.Request) -> httpx.Response:
            assert not connections["default"].in_atomic_block
            requests.append(request)
            answer = queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(answer[0], json=answer[1])

        monkeypatch.setattr(
            httpx,
            "Client",
            lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
        )
        return requests

    return setup


@pytest.mark.parametrize(
    ("response", "code"),
    [
        ((200, {"ok": True, "result": {"url": "", "pending_update_count": 0}}), None),
        ((401, {"error_code": 401, "description": "secret token"}), "auth"),
        ((500, {"description": "secret token"}), "telegram_unavailable"),
        (
            (
                200,
                {
                    "ok": True,
                    "result": {"last_error_date": 9999999999, "last_error_message": "secret"},
                },
            ),
            "telegram_webhook",
        ),
        ((200, {"ok": True, "result": {"last_error_date": 1}}), None),
        ((200, {"ok": True, "result": None}), "telegram_response"),
    ],
)
def test_telegram(responses: Any, response: Any, code: str | None) -> None:
    requests = responses(response)
    issues = health.telegram_health("123456:token")
    assert [i.code for i in issues] == ([code] if code else [])
    assert "secret" not in str(issues)
    assert len(requests) == 1 and requests[0].url.path.endswith("/getWebhookInfo")


def test_telegram_flags_a_webhook_registered_to_the_wrong_url(responses: Any) -> None:
    # A never-registered (or stale) webhook looked "ok" before, since only
    # recent delivery errors were checked.
    responses(
        (200, {"ok": True, "result": {"url": "https://old.example/secret-path"}}),
    )
    issues = health.telegram_health(
        "123456:token", expected_url="https://api.example.org/webhooks/telegram/pub0000"
    )
    assert [i.code for i in issues] == ["telegram_webhook_unregistered"]
    assert "old.example" not in str(issues)
    assert "secret-path" not in str(issues)


def test_telegram_matching_url_is_not_an_issue(responses: Any) -> None:
    responses((200, {"ok": True, "result": {"url": "https://api.example.org/webhooks/x"}}))
    issues = health.telegram_health(
        "123456:token", expected_url="https://api.example.org/webhooks/x"
    )
    assert issues == []


@pytest.mark.parametrize(
    "response", [(401, {}), (400, {"error": {"code": 190, "message": "secret"}})]
)
def test_whatsapp_invalid_token(tenants: Any, responses: Any, response: Any) -> None:
    tenants(wa_tenant())
    responses(response)
    issues = call(get_registry().by_slug["wa"])
    assert issues[0].code == "auth" and "secret" not in str(issues)


def call(tenant: Any) -> list[Any]:
    """`whatsapp_health` as `tenant_health` calls it: the tenant's channel, secrets
    and its pack's templates."""
    templates = {(t.name, t.language) for t in tenant.pack.templates} if tenant.pack else set()
    return health.whatsapp_health(tenant.document.channel, tenant.secrets, templates)


def with_template() -> Any:
    tenant = get_registry().by_slug["wa"]
    assert tenant.pack
    object.__setattr__(
        tenant, "pack", replace(tenant.pack, templates=[TemplateSpec("notice", "es", "Hola", [])])
    )
    return tenant


def test_tenant_health_flags_a_telegram_tenant_whose_webhook_is_not_registered(
    tenants: Any, responses: Any, settings: Any
) -> None:
    """`tenant_health` must compare against this tenant's *own* expected url,
    not just look for recent delivery errors."""
    from tests.helpers.integration import tg_tenant

    settings.PUBLIC_URL = "https://api.example.org"
    tenants(tg_tenant())
    responses((200, {"ok": True, "result": {"url": "https://old.example/leftover"}}))
    tenant = get_registry().by_slug["tg"]
    issues = health.tenant_health(tenant)
    assert "telegram_webhook_unregistered" in [i.code for i in issues]


@pytest.mark.parametrize(
    ("status", "language", "expected"),
    [("APPROVED", "es", []), ("PENDING", "es", ["templates"]), ("APPROVED", "en", ["templates"])],
)
def test_required_template_status_and_language(
    tenants: Any, responses: Any, status: str, language: str, expected: list[str]
) -> None:
    tenants(wa_tenant())
    tenant = with_template()
    requests = responses(
        (200, {"id": "number"}),
        (200, {"data": [{"name": "notice", "language": language, "status": status}]}),
    )
    assert [i.code for i in call(tenant)] == expected
    assert requests[0].headers["Authorization"].startswith("Bearer ")
    assert "access_token" not in str(requests[0].url)


def test_template_pagination_uses_fixed_host(tenants: Any, responses: Any) -> None:
    tenants(wa_tenant())
    tenant = with_template()
    requests = responses(
        (200, {}),
        (
            200,
            {
                "data": [],
                "paging": {
                    "next": "https://evil.invalid/?access_token=secret",
                    "cursors": {"after": "cursor"},
                },
            },
        ),
        (200, {"data": [{"name": "notice", "language": "es", "status": "APPROVED"}]}),
    )
    assert call(tenant) == []
    assert len(requests) == 3
    assert all(r.url.host == "graph.facebook.com" for r in requests)
    assert requests[-1].url.params["after"] == "cursor"


@pytest.mark.parametrize("answer", [httpx.ReadTimeout("secret"), (200, {"data": None})])
def test_health_failures_are_generic(tenants: Any, responses: Any, answer: Any) -> None:
    tenants(wa_tenant())
    tenant = with_template()
    responses((200, {}), answer)
    assert call(tenant)[0].code == "whatsapp_unavailable"


def test_pack_health_uses_context_and_sanitizes_messages(tenants: Any, monkeypatch: Any) -> None:
    tenants(wa_tenant())
    tenant = get_registry().by_slug["wa"]
    assert tenant.pack
    seen = []

    def failed_health(ctx: Any) -> list[HealthIssue]:
        seen.append(ctx)
        return [
            HealthIssue(
                "calendar_read_only",
                "El calendario no tiene permiso de escritura para la cuenta de servicio.",
                "🔴",
            ),
            HealthIssue(
                "calendar_timezone_mismatch",
                "La zona horaria del calendario no coincide con la del negocio.",
                "🟡",
            ),
        ]

    object.__setattr__(tenant, "pack", replace(tenant.pack, health=failed_health))
    monkeypatch.setattr(health, "whatsapp_health", lambda channel, secrets, templates: [])
    monkeypatch.setattr(health, "whatsapp_channel_health", lambda channel, secrets: [])
    issues = health.tenant_health(tenant)
    assert len(seen) == 1 and seen[0].contact is None
    assert [(i.code, i.severity, i.message) for i in issues] == [
        (
            "main:calendar_read_only",
            "🔴",
            "El calendario no tiene permiso de escritura para la cuenta de servicio.",
        ),
        (
            "main:calendar_timezone_mismatch",
            "🟡",
            "La zona horaria del calendario no coincide con la del negocio.",
        ),
    ]


@pytest.mark.parametrize(
    ("components", "expected_ok"),
    [
        (
            [
                {"type": "BODY", "text": "Cita el {{1}} a las {{2}}."},
                {
                    "type": "BUTTONS",
                    "buttons": [
                        {"type": "QUICK_REPLY", "text": "Confirmar"},
                        {"type": "QUICK_REPLY", "text": "Cancelar"},
                    ],
                },
            ],
            True,
        ),
        # Missing placeholder {{2}}
        (
            [
                {"type": "BODY", "text": "Cita el {{1}}."},
                {
                    "type": "BUTTONS",
                    "buttons": [
                        {"type": "QUICK_REPLY", "text": "Confirmar"},
                        {"type": "QUICK_REPLY", "text": "Cancelar"},
                    ],
                },
            ],
            False,
        ),
        # Wrong number of QUICK_REPLY buttons
        (
            [
                {"type": "BODY", "text": "Cita el {{1}} a las {{2}}."},
                {
                    "type": "BUTTONS",
                    "buttons": [{"type": "QUICK_REPLY", "text": "Confirmar"}],
                },
            ],
            False,
        ),
        # Reversed order of QUICK_REPLY buttons
        (
            [
                {"type": "BODY", "text": "Cita el {{1}} a las {{2}}."},
                {
                    "type": "BUTTONS",
                    "buttons": [
                        {"type": "QUICK_REPLY", "text": "Cancelar"},
                        {"type": "QUICK_REPLY", "text": "Confirmar"},
                    ],
                },
            ],
            False,
        ),
    ],
)
def test_whatsapp_template_components_validation(
    tenants: Any, responses: Any, components: list[dict[str, Any]], expected_ok: bool
) -> None:
    tenants(wa_tenant())
    tenant = get_registry().by_slug["wa"]
    spec = TemplateSpec(
        name="recordatorio_cita",
        language="es_ES",
        text="Recuerda que tienes cita el {1} a las {2}.",
        buttons=["Confirmar", "Cancelar"],
    )
    requests = responses(
        (200, {"id": "number"}),
        (
            200,
            {
                "data": [
                    {
                        "name": "recordatorio_cita",
                        "language": "es_ES",
                        "status": "APPROVED",
                        "components": components,
                    }
                ]
            },
        ),
    )
    assert isinstance(tenant.document.channel, WhatsAppChannel)
    assert isinstance(tenant.secrets, WhatsAppSecrets)
    issues = health.whatsapp_health(tenant.document.channel, tenant.secrets, [spec])
    assert "components" in requests[1].url.params["fields"]
    if expected_ok:
        assert issues == []
    else:
        assert len(issues) == 1
        assert issues[0].code == "templates"
        assert issues[0].severity == "🔴"


def test_tenant_health_whatsapp_needs_no_templates_when_notices_are_off(
    salon_setup: Any, responses: Any, monkeypatch: Any
) -> None:
    """AC-02: con los dos avisos apagados, el negocio sigue sin plantillas en Meta, pero
    la salud no debe pedirlas: solo consulta el número."""
    setup, _ = salon_setup
    tenant = setup()
    monkeypatch.setattr(health, "whatsapp_channel_health", lambda channel, secrets: [])
    requests = responses((200, {"id": "number"}))
    issues = health.tenant_health(tenant)
    assert "templates" not in [i.code for i in issues]
    assert len(requests) == 1


def test_tenant_health_whatsapp_auth_still_checked_without_templates(
    salon_setup: Any, responses: Any, monkeypatch: Any
) -> None:
    setup, _ = salon_setup
    tenant = setup()
    monkeypatch.setattr(health, "whatsapp_channel_health", lambda channel, secrets: [])
    responses((401, {}))
    issues = health.tenant_health(tenant)
    assert [i.code for i in issues] == ["auth"]


def test_tenant_health_whatsapp_requires_only_the_active_notice_template(
    salon_setup: Any, responses: Any, monkeypatch: Any
) -> None:
    setup, _ = salon_setup
    tenant = setup(config={"reminders_enabled": True})
    monkeypatch.setattr(health, "whatsapp_channel_health", lambda channel, secrets: [])
    responses((200, {"id": "number"}), (200, {"data": []}))
    issues = health.tenant_health(tenant)
    assert [i.code for i in issues] == ["templates"]


def test_tenant_health_whatsapp_ignores_a_missing_unused_template(
    salon_setup: Any, responses: Any, monkeypatch: Any
) -> None:
    """Missing `confirmacion_cita` must not fail the check when only `reminders_enabled`
    is on."""
    setup, _ = salon_setup
    tenant = setup(config={"reminders_enabled": True})
    monkeypatch.setattr(health, "whatsapp_channel_health", lambda channel, secrets: [])
    responses(
        (200, {"id": "number"}),
        (
            200,
            {
                "data": [
                    {
                        "name": "recordatorio_cita",
                        "language": "es_ES",
                        "status": "APPROVED",
                        "components": [
                            {"type": "BODY", "text": "Recuerda el {{1}} a las {{2}}."},
                            {
                                "type": "BUTTONS",
                                "buttons": [
                                    {"type": "QUICK_REPLY", "text": "Confirmar"},
                                    {"type": "QUICK_REPLY", "text": "Cancelar"},
                                ],
                            },
                        ],
                    }
                ]
            },
        ),
    )
    issues = health.tenant_health(tenant)
    assert issues == []


def test_cached_result_survives_day_deadline(tenants: Any, monkeypatch: Any) -> None:
    tenants()
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    assert health.daily("test", lambda: [health.Issue("x", "Problema")])
    monkeypatch.setattr(timezone, "now", lambda: now + timedelta(days=2))
    with pytest.raises(RuntimeError):
        health.daily("test", lambda: (_ for _ in ()).throw(RuntimeError()))
    from django.core.cache import cache

    assert cache.get("health:test")["issues"][0].code == "x"


def test_daily_recheck_forced_when_required_templates_grow(tenants: Any, monkeypatch: Any) -> None:
    """AC-05: a business turning on a notice it did not send before must not trust a
    still-fresh cached result that never covered the new template, even same-day."""
    tenants()
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    calls = []

    def check() -> list[Any]:
        calls.append(1)
        return []

    health.daily("t", check, required={("a", "es")})
    assert len(calls) == 1
    # Still fresh, same required set: cached, no recheck.
    health.daily("t", check, required={("a", "es")})
    assert len(calls) == 1
    # A newly required template the cached result never covered: recheck now.
    health.daily("t", check, required={("a", "es"), ("b", "es")})
    assert len(calls) == 2


def test_daily_old_cache_entry_without_covered_is_accepted(tenants: Any, monkeypatch: Any) -> None:
    """A snapshot written before this field existed has no `covered` key; it must keep
    being trusted (never forced stale) regardless of what is now required."""
    tenants()
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    from django.core.cache import cache

    cache.set("health:old", {"checked_at": now.timestamp(), "issues": []}, timeout=None)
    calls: list[int] = []

    def check() -> list[Any]:
        calls.append(1)
        return []

    issues = health.daily("old", check, required={("a", "es")})
    assert issues == [] and not calls
