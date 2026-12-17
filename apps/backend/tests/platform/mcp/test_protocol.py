"""AC-03: el protocolo MCP que responde el servidor."""

import json
from typing import Any, Literal

import pytest

from autobot.mcp import server
from autobot.mcp.tool import Arguments, Tool
from autobot.mcp.tools import deployment
from tests.platform.mcp.conftest import PROTOCOL, McpClient, is_error, text_of

pytestmark = [pytest.mark.django_db(transaction=True, databases=["default", "owner"])]


class FakeArguments(Arguments):
    state: Literal["open", "closed"] = "open"


def boom(arguments: FakeArguments) -> Any:
    if arguments.state == "closed":
        raise RuntimeError("detalle interno")
    return {"state": arguments.state}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(server.TOOLS, "fake", Tool("fake", "De prueba.", FakeArguments, boom))


def result(response: Any) -> Any:
    assert response.status_code == 200, response.content
    assert response["Content-Type"] == "application/json"
    body = response.json()
    assert body["jsonrpc"] == "2.0" and body["id"] == 1
    return body["result"]


@pytest.mark.parametrize("version", ["2025-03-26", "2025-06-18", "2025-11-25"])
def test_initialize(mcp: McpClient, version: str) -> None:
    answer = result(mcp.rpc("initialize", {"protocolVersion": version}))
    assert answer["protocolVersion"] == version
    assert answer["capabilities"] == {"tools": {}}
    assert "Mcp-Session-Id" not in mcp.rpc("initialize", {}).headers
    assert 0 < len(answer["instructions"]) < 4096


def test_initialize_with_an_unknown_version_offers_the_latest(mcp: McpClient) -> None:
    answer = result(mcp.rpc("initialize", {"protocolVersion": "2030-01-01"}))
    assert answer["protocolVersion"] == PROTOCOL


def test_initialized_notification(mcp: McpClient) -> None:
    response = mcp.rpc("notifications/initialized", id=None)
    assert response.status_code == 202
    assert response.content == b""


def test_ping(mcp: McpClient) -> None:
    assert result(mcp.rpc("ping", HTTP_MCP_PROTOCOL_VERSION=PROTOCOL)) == {}


def test_tools_list(mcp: McpClient) -> None:
    tools = {tool["name"]: tool for tool in result(mcp.rpc("tools/list"))["tools"]}
    listed = tools["deployment"]
    assert listed["annotations"] == {"readOnlyHint": True}
    assert "producción" in listed["description"]
    assert listed["inputSchema"]["additionalProperties"] is False
    assert deployment.TOOLS[0].name == "deployment"


def test_tools_call(mcp: McpClient, fake: None) -> None:
    response = mcp.call("fake")
    assert not is_error(response)
    assert '{"state":"open"}' in text_of(response)


def test_server_discover_asks_for_the_classic_handshake(mcp: McpClient) -> None:
    response = mcp.rpc("server/discover", HTTP_MCP_PROTOCOL_VERSION="2026-07-28")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32601


@pytest.mark.parametrize("method", ["get", "delete", "put"])
def test_only_post(mcp: McpClient, method: str) -> None:
    response = getattr(mcp.client, method)("/api/panel/mcp", HTTP_HOST="127.0.0.1", **mcp.headers)
    assert response.status_code == 405
    assert response["Allow"] == "POST"


def test_unsupported_protocol_version(mcp: McpClient) -> None:
    assert mcp.rpc("ping", HTTP_MCP_PROTOCOL_VERSION="2024-01-01").status_code == 400


@pytest.mark.parametrize("arguments", [{"state": "other"}, {"nope": 1}, [1], "x"])
def test_invalid_arguments_name_the_admitted_values(
    mcp: McpClient, fake: None, arguments: Any
) -> None:
    response = mcp.rpc("tools/call", {"name": "fake", "arguments": arguments})
    assert is_error(response)
    assert "state" in text_of(response)


def test_literal_values_are_listed(mcp: McpClient, fake: None) -> None:
    text = text_of(mcp.call("fake", {"state": "other"}))
    assert "'open'" in text and "'closed'" in text


def test_a_failing_tool_does_not_leak_the_exception(mcp: McpClient, fake: None) -> None:
    response = mcp.call("fake", {"state": "closed"})
    assert is_error(response)
    assert "detalle interno" not in text_of(response)


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ("{", 400, -32700),
        ("[" * 100_000, 400, -32700),
        ("[]", 400, -32600),
        ('"x"', 400, -32600),
        ('{"method":"ping","id":1}', 400, -32600),
        ('{"jsonrpc":"2.0","id":1}', 400, -32600),
        ('{"jsonrpc":"2.0","id":{},"method":"ping"}', 400, -32600),
        ('{"jsonrpc":"2.0","id":1,"method":"ping","params":[1]}', 200, -32602),
        ('{"jsonrpc":"2.0","id":1,"method":"resources/list"}', 200, -32601),
        ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":[1]}}', 200, -32602),
        ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"no"}}', 200, -32602),
    ],
)
def test_bad_messages_are_never_a_500(mcp: McpClient, body: str, status: int, code: int) -> None:
    response = mcp.raw(body)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code


def test_too_large_body(mcp: McpClient, settings: Any) -> None:
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = 100
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"x": "a" * 200}})
    assert mcp.raw(body).status_code == 413


def test_client_responses_are_accepted(mcp: McpClient) -> None:
    assert mcp.raw('{"jsonrpc":"2.0","id":7,"result":{}}').status_code == 202


def test_null_arguments_are_no_arguments(mcp: McpClient, fake: None) -> None:
    assert not is_error(mcp.rpc("tools/call", {"name": "fake", "arguments": None}))
