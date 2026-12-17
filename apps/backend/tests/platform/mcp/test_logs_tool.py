"""AC-11: la herramienta `logs` y los filtros `event_id` y `job` de la API del panel."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import pytest

from autobot.tenancy.models import Tenant
from tests.helpers.integration import tg_tenant
from tests.platform.mcp.conftest import McpClient, is_error, text_of
from tests.platform.panel.conftest import get

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner"])
NOW = datetime(2026, 11, 4, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in ("autobot.panel.services.logs", "autobot.mcp.tools.logs"):
        monkeypatch.setattr(f"{module}.timezone.now", lambda: NOW)


class VictoriaLogs:
    """Guarda las consultas recibidas y contesta con `lines`."""

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.lines: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.queries.append(request.url.params["query"])
        return httpx.Response(200, text="\n".join(json.dumps(line) for line in self.lines))


@pytest.fixture
def backend(settings: Any, monkeypatch: pytest.MonkeyPatch) -> VictoriaLogs:
    settings.VICTORIALOGS_URL = "http://logs.test"
    fake = VictoriaLogs()
    original = httpx.Client
    monkeypatch.setattr(
        "autobot.panel.services.logs.httpx.Client",
        lambda **kwargs: original(transport=httpx.MockTransport(fake), **kwargs),
    )
    return fake


def data_of(response: Any) -> Any:
    assert not is_error(response), text_of(response)
    return json.loads(text_of(response).splitlines()[3])


def time_range(start: timedelta, end: timedelta = timedelta()) -> str:
    return f'_time:["{(NOW - start).isoformat()}", "{(NOW - end).isoformat()}"]'


def test_defaults_to_one_hour_and_100_lines(mcp: McpClient, backend: VictoriaLogs) -> None:
    data = data_of(mcp.call("logs"))
    assert backend.queries == [
        time_range(timedelta(hours=1)) + " | sort by (_time) desc | limit 101"
    ]
    assert data == {
        "clipped": False,
        "truncated": False,
        "from": (NOW - timedelta(hours=1)).isoformat(),
        "to": NOW.isoformat(),
        "items": [],
    }


def test_every_filter(mcp: McpClient, backend: VictoriaLogs, tenants: Any) -> None:
    doc = tg_tenant()
    tenants(doc)
    tenant_id = Tenant.objects.using("owner").get(slug=doc["slug"]).id
    mcp.call(
        "logs",
        {
            "tenant": doc["slug"],
            "level": "error",
            "service": "worker-inbound",
            "q": 'fallo "raro"',
            "event_id": "ev-1",
            "job": "process_event",
        },
    )
    (query,) = backend.queries
    for part in (
        f'(tenant:="{doc["slug"]}" OR tenant:="{tenant_id}")',
        'level:="ERROR"',
        'service:="worker-inbound"',
        '_msg:"fallo \\"raro\\""',
        'event_id:="ev-1"',
        'job:="process_event"',
    ):
        assert part in query


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"since": "2h"}, time_range(timedelta(hours=2))),
        ({"since": "7d"}, time_range(timedelta(days=7))),
        ({"since": "3h", "until": "30m"}, time_range(timedelta(hours=3), timedelta(minutes=30))),
        ({"until": "2h"}, time_range(timedelta(hours=3), timedelta(hours=2))),
        (
            {"since": "2026-11-04T10:00:00+01:00", "until": "2026-11-04T11:00:00Z"},
            time_range(timedelta(hours=3), timedelta(hours=1)),
        ),
    ],
)
def test_ranges(
    mcp: McpClient, backend: VictoriaLogs, arguments: dict[str, str], expected: str
) -> None:
    data_of(mcp.call("logs", arguments))
    assert backend.queries[0].startswith(expected + " | ")


def test_says_when_the_range_was_clipped(mcp: McpClient, backend: VictoriaLogs) -> None:
    data = data_of(mcp.call("logs", {"since": "90d"}))
    assert data["clipped"] is True
    assert data["from"] == (NOW - timedelta(days=31)).isoformat()


def test_an_expired_range_is_empty_and_clipped(mcp: McpClient, backend: VictoriaLogs) -> None:
    data = data_of(mcp.call("logs", {"since": "90d", "until": "60d"}))
    assert data["clipped"] is True
    assert data["items"] == []
    assert data["from"] < data["to"]
    assert backend.queries == []


def test_says_when_lines_are_missing(mcp: McpClient, backend: VictoriaLogs) -> None:
    backend.lines = [{"_msg": str(i)} for i in range(3)]
    data = data_of(mcp.call("logs", {"limit": 2}))
    assert data["truncated"] is True
    assert [item["_msg"] for item in data["items"]] == ["0", "1"]
    assert backend.queries[0].endswith("| limit 3")


def test_lines_without_noise(mcp: McpClient, backend: VictoriaLogs) -> None:
    backend.lines = [
        {"_msg": "x", "_stream": '{service="web"}', "_stream_id": "0001", "job": "", "n": 0}
    ]
    assert data_of(mcp.call("logs"))["items"] == [{"_msg": "x", "n": 0}]


@pytest.mark.parametrize(
    ("arguments", "admitted"),
    [
        ({"since": "ayer"}, "2h"),
        ({"since": "2026-11-04T10:00:00"}, "zona"),
        ({"until": "99999d"}, "2h"),
        ({"since": "0001-01-01T00:00:00+00:00"}, "2h"),
        ({"until": "9999-12-31T23:59:59-05:00"}, "2h"),
        ({"since": "1h", "until": "2h"}, "Rango"),
        ({"level": "ruidoso"}, "ERROR"),
        ({"limit": 1001}, "1000"),
        ({"limit": 0}, "1"),
        ({"tenant": "no-existe"}, "no-existe"),
    ],
)
def test_invalid_arguments(
    mcp: McpClient, backend: VictoriaLogs, arguments: dict[str, Any], admitted: str
) -> None:
    response = mcp.call("logs", arguments)
    assert is_error(response)
    assert admitted in text_of(response)
    assert backend.queries == []


def test_a_deleted_tenant_can_be_asked_by_id(mcp: McpClient, backend: VictoriaLogs) -> None:
    gone = "9f8b6c1e-0000-4000-8000-000000000000"
    data_of(mcp.call("logs", {"tenant": gone.upper()}))
    assert f'tenant:="{gone}"' in backend.queries[0]


def test_without_victorialogs(mcp: McpClient, settings: Any) -> None:
    settings.VICTORIALOGS_URL = ""
    response = mcp.call("logs")
    assert is_error(response)
    assert "logs" in text_of(response)


@pytest.mark.parametrize("field", ["event_id", "job"])
def test_panel_api_accepts_the_new_filters(
    authed_client: Any, backend: VictoriaLogs, field: str
) -> None:
    response = get(authed_client, "logs?" + urlencode({field: 'a"b'}))
    assert response.status_code == 200, response.content
    assert f"{field}:={json.dumps('a"b')}" in backend.queries[0]
