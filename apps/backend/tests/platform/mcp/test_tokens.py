"""AC-02: alta, caducidad, huella, revocación y permisos de los tokens del MCP."""

import hashlib
from datetime import timedelta
from typing import Any

import pytest
from django.core.management import call_command
from django.db import connections
from django.utils import timezone

from autobot.db.grants import SENSITIVE_TABLES, apply
from autobot.management.commands import panel_user
from autobot.mcp import tokens
from autobot.ops import audit
from autobot.ops.logging import redact
from autobot.ops.models import AuditEvent, McpToken
from tests.platform.mcp.conftest import new_token
from tests.platform.panel.conftest import get, post

pytestmark = [pytest.mark.django_db(transaction=True, databases=["default", "owner"])]


def rows() -> list[McpToken]:
    return list(McpToken.objects.using("owner").order_by("created_at"))


def actions() -> list[str]:
    query = AuditEvent.objects.using("owner").filter(action__startswith="mcp_token")
    return [event.action for event in query.order_by("id")]


def create(client: Any, ttl: str = "12h") -> Any:
    return post(client, "mcp-tokens", {"name": "portátil", "ttl": ttl})


def test_create_requires_recent_totp(authed_client: Any) -> None:
    response = create(authed_client)
    assert response.status_code == 403
    assert response.json()["code"] == "reauth_required"
    assert rows() == []


def test_token_is_shown_once_and_only_its_hash_is_stored(reauthed_client: Any) -> None:
    response = create(reauthed_client)
    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
    plain = response.json()["token"]
    assert plain.startswith("abmcp_") and len(plain) > 40
    (row,) = rows()
    assert row.token_hash == hashlib.sha256(plain.encode()).hexdigest()
    listed = get(reauthed_client, "mcp-tokens")
    assert [item["id"] for item in listed.json()] == [str(row.id)]
    assert plain not in listed.content.decode()
    assert row.token_hash not in listed.content.decode()
    with connections["owner"].cursor() as cursor:
        cursor.execute("SELECT row_to_json(t)::text FROM mcp_token t")
        assert plain not in cursor.fetchone()[0]
    assert actions() == ["mcp_token.create"]
    assert plain not in str(list(AuditEvent.objects.using("owner").values()))


@pytest.mark.parametrize(
    ("ttl", "delta"),
    [("12h", timedelta(hours=12)), ("7d", timedelta(days=7)), ("30d", timedelta(days=30))],
)
def test_allowed_expiries(reauthed_client: Any, ttl: str, delta: timedelta) -> None:
    before = timezone.now()
    assert create(reauthed_client, ttl).status_code == 200
    (row,) = rows()
    assert before + delta <= row.expires_at <= timezone.now() + delta


@pytest.mark.parametrize("payload", [{"name": "x", "ttl": "1y"}, {"name": "x"}, {"ttl": "12h"}])
def test_other_expiries_and_missing_fields_are_rejected(
    reauthed_client: Any, payload: dict[str, str]
) -> None:
    assert post(reauthed_client, "mcp-tokens", payload).status_code == 422
    assert rows() == []


def test_revoke(reauthed_client: Any) -> None:
    plain = create(reauthed_client).json()["token"]
    assert tokens.authenticate(plain) is not None
    (row,) = rows()
    assert post(reauthed_client, f"mcp-tokens/{row.id}/revoke").status_code == 200
    assert tokens.authenticate(plain) is None
    assert actions() == ["mcp_token.create", "mcp_token.revoke"]
    # Revocar dos veces no cambia nada ni repite la auditoría.
    assert post(reauthed_client, f"mcp-tokens/{row.id}/revoke").status_code == 200
    assert actions() == ["mcp_token.create", "mcp_token.revoke"]


def test_revoke_unknown_token(authed_client: Any) -> None:
    response = post(authed_client, "mcp-tokens/0198c0de-0000-7000-8000-000000000000/revoke")
    assert response.status_code == 404


def test_routes_need_a_session() -> None:
    from django.test import Client

    assert get(Client(), "mcp-tokens").status_code == 401


@pytest.mark.parametrize("action", ["set-password", "reset-totp"])
def test_panel_user_revokes_every_token(
    user: Any, action: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    plains = [new_token(user)[1], new_token(user, ttl="30d")[1]]
    monkeypatch.setattr(panel_user, "read_new_password", lambda: "0tra-Clave-Larga-42")
    call_command("panel_user", action, user.username)
    assert [tokens.authenticate(plain) for plain in plains] == [None, None]
    assert all(row.revoked_at for row in rows())
    event = AuditEvent.objects.using("owner").filter(action__startswith="panel_user").get()
    assert event.details["mcp_tokens_revoked"] == 2


def test_last_used_is_written_at_most_once_a_minute(user: Any) -> None:
    row, plain = new_token(user)
    assert row.last_used_at is None
    tokens.authenticate(plain)
    first = McpToken.objects.using("owner").get(pk=row.pk).last_used_at
    assert first is not None
    tokens.authenticate(plain)
    assert McpToken.objects.using("owner").get(pk=row.pk).last_used_at == first
    McpToken.objects.using("owner").filter(pk=row.pk).update(
        last_used_at=first - timedelta(seconds=61)
    )
    tokens.authenticate(plain)
    renewed = McpToken.objects.using("owner").get(pk=row.pk).last_used_at
    assert renewed is not None and renewed > first


def test_application_roles_cannot_read_the_table() -> None:
    assert "mcp_token" in SENSITIVE_TABLES
    apply(connections["owner"])
    with connections["owner"].cursor() as cursor:
        for role in ("fp_app", "fp_readonly"):
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                cursor.execute("SELECT has_table_privilege(%s, 'mcp_token', %s)", [role, privilege])
                assert cursor.fetchone() == (False,), (role, privilege)


def test_redaction_masks_the_prefix() -> None:
    plain = "abmcp_" + "Ab3-_" * 9
    assert "abmcp_" not in redact(f"fallo con {plain} al conectar")


@pytest.mark.parametrize("operation", ["create", "revoke"])
def test_nothing_changes_if_the_audit_fails(
    reauthed_client: Any, user: Any, operation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    row, plain = new_token(user)

    def fail(**kwargs: Any) -> None:
        raise RuntimeError("sin auditoría")

    monkeypatch.setattr(audit, "record", fail)
    reauthed_client.raise_request_exception = False
    if operation == "create":
        assert create(reauthed_client).status_code == 500
    else:
        assert post(reauthed_client, f"mcp-tokens/{row.id}/revoke").status_code == 500
    assert [item.pk for item in rows()] == [row.pk]
    assert tokens.authenticate(plain) is not None
