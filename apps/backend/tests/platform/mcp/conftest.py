"""Usuario, sesión del panel, token y cliente MCP de los tests del MCP. Las tareas de las
herramientas los reutilizan; los negocios salen de la fixture global `tenants`."""

import json
from typing import Any

import pytest
from django.test import Client

from autobot.mcp import tokens
from tests.platform.panel.conftest import (  # noqa: F401 (fixtures reexportadas)
    HOST,
    authed_client,
    get,
    next_otp,
    post,
    reauthed_client,
    step_up,
    user,
)

URL = "/api/panel/mcp"
PROTOCOL = "2025-11-25"


def new_token(user: Any, ttl: str = "12h", name: str = "portátil") -> tuple[Any, str]:
    return tokens.create(user_id=user.pk, name=name, ttl=ttl)


def bearer(token: str) -> dict[str, str]:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


class McpClient:
    def __init__(self, token: str | None) -> None:
        self.client = Client()
        self.headers = {} if token is None else bearer(token)

    def raw(self, body: str, **headers: str) -> Any:
        return self.client.post(
            URL,
            data=body,
            content_type="application/json",
            HTTP_HOST=HOST,
            **{**self.headers, **headers},
        )

    def rpc(self, method: str, params: Any = None, id: Any = 1, **headers: str) -> Any:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if id is not None:
            message["id"] = id
        if params is not None:
            message["params"] = params
        return self.raw(json.dumps(message), **headers)

    def call(self, tool: str, arguments: dict[str, Any] | None = None) -> Any:
        return self.rpc("tools/call", {"name": tool, "arguments": arguments or {}})


@pytest.fixture
def token(user: Any) -> str:
    return new_token(user)[1]


@pytest.fixture
def mcp(token: str) -> McpClient:
    return McpClient(token)


def text_of(response: Any) -> str:
    assert response.status_code == 200, response.content
    return str(response.json()["result"]["content"][0]["text"])


def is_error(response: Any) -> bool:
    assert response.status_code == 200, response.content
    return bool(response.json()["result"].get("isError"))
