"""AC-01: quién entra en `/api/panel/mcp`."""

from datetime import timedelta
from typing import Any

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.utils import timezone

from autobot.mcp import server, tokens
from autobot.ops.models import McpToken
from tests.platform.mcp.conftest import URL, McpClient, bearer, new_token
from tests.platform.panel.conftest import HOST

pytestmark = [pytest.mark.django_db(transaction=True, databases=["default", "owner"])]


@pytest.fixture
def executed(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []
    monkeypatch.setattr(server, "handle", lambda *args: calls.append(args))
    return calls


def rejected(client: McpClient, executed: list[Any], **headers: str) -> None:
    response = client.call("deployment") if not headers else client.rpc("ping", **headers)
    assert response.status_code == 401
    assert response["WWW-Authenticate"] == "Bearer"
    assert executed == []


@pytest.mark.parametrize("value", [None, "abmcp_desconocido", "otra-cosa"])
def test_without_a_known_token(value: str | None, executed: list[Any]) -> None:
    rejected(McpClient(value), executed)


def test_other_scheme(user: Any, executed: list[Any]) -> None:
    plain = new_token(user)[1]
    rejected(McpClient(None), executed, HTTP_AUTHORIZATION=f"Basic {plain}")


def test_expired(user: Any, executed: list[Any]) -> None:
    row, plain = new_token(user)
    McpToken.objects.using("owner").filter(pk=row.pk).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    rejected(McpClient(plain), executed)


def test_revoked(user: Any, executed: list[Any]) -> None:
    row, plain = new_token(user)
    tokens.revoke(row.id)
    rejected(McpClient(plain), executed)


@pytest.mark.parametrize("change", [{"is_active": False}, {"is_staff": False}])
def test_disabled_user(user: Any, change: dict[str, bool], executed: list[Any]) -> None:
    plain = new_token(user)[1]
    get_user_model().objects.using("owner").filter(pk=user.pk).update(**change)
    rejected(McpClient(plain), executed)


def test_session_cookie_alone(authed_client: Client, executed: list[Any]) -> None:
    response = authed_client.post(URL, data="{}", content_type="application/json", HTTP_HOST=HOST)
    assert response.status_code == 401
    assert executed == []


def test_valid_token_creates_no_session(mcp: McpClient) -> None:
    response = mcp.rpc("ping")
    assert response.status_code == 200
    assert not response.cookies


@pytest.mark.parametrize("method", ["get", "post", "delete"])
def test_public_edge_gets_404(token: str, method: str, executed: list[Any]) -> None:
    response = getattr(Client(), method)(
        URL, HTTP_HOST=HOST, HTTP_X_AUTOBOT_EDGE="public", **bearer(token)
    )
    assert response.status_code == 404
    assert executed == []


def test_without_owner_alias_503(token: str, executed: list[Any]) -> None:
    only_default = {"default": settings.DATABASES["default"]}
    with override_settings(DATABASES=only_default):
        assert McpClient(token).rpc("ping").status_code == 503
    assert executed == []


@pytest.mark.parametrize("origin", ["http://127.0.0.1:18000", "null", "https://otro.example", ""])
def test_any_origin_is_forbidden(token: str, origin: str, executed: list[Any]) -> None:
    assert McpClient(token).rpc("ping", HTTP_ORIGIN=origin).status_code == 403
    assert executed == []
