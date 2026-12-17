"""AC-09: las herramientas `status`, `tenants` e `incidents`."""

import json
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

import pytest
from django.db import connections
from django.utils import timezone

from autobot.ops.models import OpsAlert
from autobot.panel.services import incidents as incidents_service
from autobot.panel.services import tenants as tenants_service
from autobot.panel.services.overview import tenant_rows
from autobot.runtime.jobs import app as queue_app
from autobot.tenancy.models import Tenant
from tests.helpers.integration import tg_tenant
from tests.platform.mcp.conftest import McpClient, is_error, text_of
from tests.platform.panel.conftest import get
from tests.platform.tenancy.helpers import TG_SECRETS, demo_tenant_yaml

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner", "readonly"])


def data_of(response: Any) -> Any:
    assert not is_error(response), text_of(response)
    return json.loads(text_of(response).splitlines()[3])


def error_of(response: Any) -> str:
    assert is_error(response), text_of(response)
    return text_of(response)


def dump(value: Any) -> Any:
    """Lo que la herramienta serializa de un esquema del panel."""
    if isinstance(value, list):
        return [dump(item) for item in value]
    return value.model_dump(mode="json")


@pytest.fixture
def seeded(tenants: Any) -> Any:
    docs = tg_tenant("mcpa"), demo_tenant_yaml("mcpdemo")
    tenants(*docs)
    return docs


@pytest.fixture(autouse=True)
def quiet(settings: Any) -> None:
    # Ni la sonda del certificado propio ni la de VictoriaLogs.
    settings.PUBLIC_URL = ""
    settings.VICTORIALOGS_URL = ""


def open_incident(kind: str = "critical", **fields: Any) -> OpsAlert:
    defaults: dict[str, Any] = {
        "severity": "warning",
        "text": f"🟠 {kind}",
        "last_seen_at": timezone.now(),
    }
    return OpsAlert.objects.using("owner").create(kind=kind, **{**defaults, **fields})


def tenant_id(slug: str) -> Any:
    return Tenant.objects.using("owner").get(slug=slug).id


# ── status ──────────────────────────────────────────────────────────────────


def test_status_is_the_summary_and_the_system_screen(
    mcp: McpClient, seeded: Any, authed_client: Any
) -> None:
    open_incident(severity="critical", tenant_id=tenant_id("mcpa"))
    data = data_of(mcp.call("status"))
    overview = get(authed_client, "overview").json()
    system = get(authed_client, "system").json()
    for key in ("status", "tenants", "incidents_open"):
        assert data["overview"][key] == overview[key], key
    assert data["overview"]["status"]["level"] == "critical"
    assert data["overview"]["month"]["inbound"] == overview["month"]["inbound"]
    # La lista de negocios la da `tenants`; las muestras y los despliegues no van.
    assert "tenant_rows" not in data["overview"]
    assert set(data["system"]) == set(system) - {"samples", "deploys"}
    for key in ("database", "queues", "flow", "integrations", "containers"):
        assert key in data["system"]


def test_status_takes_no_arguments(mcp: McpClient) -> None:
    assert "ninguno" in error_of(mcp.call("status", {"slug": "mcpa"}))


# ── tenants ─────────────────────────────────────────────────────────────────


def test_tenants_lists_the_same_rows_as_the_panel(mcp: McpClient, seeded: Any) -> None:
    data = data_of(mcp.call("tenants"))
    assert data["tenants"] == dump(tenant_rows(timezone.now()))
    assert {row["slug"] for row in data["tenants"]} == {"mcpa", "mcpdemo"}


def test_tenants_detail_has_checklist_secrets_and_versions(mcp: McpClient, seeded: Any) -> None:
    response = mcp.call("tenants", {"slug": "mcpa"})
    data = data_of(response)
    detail = dump(tenants_service.tenant_detail("mcpa"))
    assert data["document"] == detail.pop("document")
    assert data["detail"] == detail
    assert data["checklist"] == dump(tenants_service.tenant_checklist("mcpa"))
    assert data["secrets"] == dump(tenants_service.tenant_secrets("mcpa"))
    assert data["secrets"]["readable"]
    assert {field["name"] for field in data["secrets"]["fields"] if field["set"]} == set(TG_SECRETS)
    assert data["versions"] == dump(tenants_service.tenant_versions("mcpa", limit=20))
    for value in TG_SECRETS.values():
        assert value not in text_of(response)


def test_tenants_versions_are_the_last_twenty(mcp: McpClient, tenants: Any) -> None:
    doc = tg_tenant("mcpa")
    for number in range(22):
        tenants({**doc, "name": f"Nombre {number}"})
    versions = data_of(mcp.call("tenants", {"slug": "mcpa"}))["versions"]
    assert len(versions) == 20
    assert versions[0]["version"] > versions[-1]["version"] > 1


def test_tenants_demo_has_no_secrets(mcp: McpClient, seeded: Any) -> None:
    assert data_of(mcp.call("tenants", {"slug": "mcpdemo"}))["secrets"] is None


def test_tenants_version_returns_that_document(mcp: McpClient, seeded: Any) -> None:
    data = data_of(mcp.call("tenants", {"slug": "mcpa", "version": 1}))
    assert data == dump(tenants_service.tenant_version("mcpa", 1))
    assert data["document"]["slug"] == "mcpa"


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"slug": "nadie"}, "No se encuentra el negocio"),
        ({"slug": "mcpa", "version": 99}, "No se encuentra esa versión"),
        ({"version": 1}, "`version` necesita `slug`"),
        ({"slug": "mcpa", "version": 0}, "version"),
    ],
)
def test_tenants_errors(
    mcp: McpClient, seeded: Any, arguments: dict[str, Any], message: str
) -> None:
    assert message in error_of(mcp.call("tenants", arguments))


# ── incidents ───────────────────────────────────────────────────────────────


def failed_jobs(count: int) -> OpsAlert:
    task = "send_message"
    ids = [queue_app.configure_task(task).defer() for _ in range(count)]
    at = timezone.now() - timedelta(minutes=5)
    with connections["owner"].cursor() as db:
        db.execute("UPDATE procrastinate_jobs SET status='failed' WHERE id=ANY(%s)", [ids])
        for job_id in ids:
            db.execute(
                "INSERT INTO procrastinate_events(job_id, type, at) VALUES (%s, 'failed', %s)",
                [job_id, at],
            )
    return open_incident(
        f"failed_job:{task}",
        case_count=count,
        auto_resolves=False,
        review_watermark=at - timedelta(hours=1),
    )


@pytest.mark.usefixtures("clean_jobs")
def test_incidents_open_is_the_panel_list(mcp: McpClient, seeded: Any) -> None:
    open_incident(severity="critical", tenant_id=tenant_id("mcpa"))
    failed_jobs(2)
    data = data_of(mcp.call("incidents"))
    panel = dump(incidents_service.open_list())
    for item in panel["items"]:
        del item["cases"], item["cases_next_cursor"]
    assert data == panel
    assert data["total"] == 2
    assert data_of(mcp.call("incidents", {"state": "open"})) == data


def test_incidents_closed_is_the_history_with_cursor(mcp: McpClient) -> None:
    now = timezone.now()
    for number in range(51):
        # Texto largo: con las 50 del panel la página ya no cabría en el recorte.
        open_incident(
            f"warning{number}",
            resolved_at=now - timedelta(minutes=number),
            resolved_by="auto",
            text="x" * 1000,
        )
    first = data_of(mcp.call("incidents", {"state": "closed"}))
    assert first == dump(incidents_service.closed_page(limit=20))
    assert len(first["items"]) == 20 and first["next_cursor"]
    kinds, cursor = [], first["next_cursor"]
    while cursor:
        page = data_of(mcp.call("incidents", {"state": "closed", "cursor": cursor}))
        kinds += [item["kind"] for item in page["items"]]
        cursor = page["next_cursor"]
    assert kinds == [f"warning{number}" for number in range(20, 51)]


@pytest.mark.usefixtures("clean_jobs")
def test_incidents_cases_of_one_with_cursor(mcp: McpClient) -> None:
    alert = failed_jobs(incidents_service.PREVIEW + 1)
    first = data_of(mcp.call("incidents", {"incident_id": str(alert.id)}))
    assert first == dump(incidents_service.case_page(alert))
    assert len(first["items"]) == incidents_service.PREVIEW
    rest = data_of(
        mcp.call("incidents", {"incident_id": str(alert.id), "cursor": first["next_cursor"]})
    )
    assert len(rest["items"]) == 1 and rest["next_cursor"] is None


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"incident_id": "00000000-0000-0000-0000-000000000000"}, "No existe la incidencia"),
        ({"incident_id": "no-es-un-uuid"}, "incident_id"),
        ({"state": "todas"}, "'open' or 'closed'"),
        ({"cursor": "abc"}, "`cursor`"),
        ({"state": "closed", "cursor": "abc"}, "no válid"),
    ],
)
def test_incidents_errors(mcp: McpClient, arguments: dict[str, Any], message: str) -> None:
    assert message in error_of(mcp.call("incidents", arguments))


# ── recorte ─────────────────────────────────────────────────────────────────


def test_a_clipped_ficha_loses_the_document_and_not_the_health(
    mcp: McpClient, tenants: Any
) -> None:
    tenants({**tg_tenant("mcpa"), "config": {"nota": "x" * 45_000}})
    text = text_of(mcp.call("tenants", {"slug": "mcpa"}))
    assert "[Recortado" in text
    for key in ('"health":', '"open_alerts":', '"month":'):
        assert key in text


def test_a_clipped_open_list_keeps_the_counts(mcp: McpClient) -> None:
    for number in range(60):
        open_incident(f"warning{number}", text="x" * 1000)
    text = text_of(mcp.call("incidents"))
    assert "[Recortado" in text
    assert '"total":60,"by_severity":' in text


# ── sin efectos ─────────────────────────────────────────────────────────────


@contextmanager
def recorded_writes() -> Iterator[list[str]]:
    seen: list[str] = []

    def record(execute: Callable[..., Any], sql: str, params: Any, many: bool, context: Any) -> Any:
        if sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            seen.append(sql)
        return execute(sql, params, many, context)

    with (
        connections["default"].execute_wrapper(record),
        connections["owner"].execute_wrapper(record),
    ):
        yield seen


@pytest.mark.usefixtures("clean_jobs")
def test_no_tool_calls_out_nor_writes(
    mcp: McpClient, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    alert = failed_jobs(1)
    open_incident("outbound_ambiguous", tenant_id=tenant_id("mcpa"), case_count=1)
    calls: list[Any] = []

    def connect(sock: socket.socket, address: Any) -> None:
        calls.append(address)
        raise OSError("sin red")

    # La base de datos va por libpq, no por `socket`: cualquier conexión es un proveedor.
    monkeypatch.setattr(socket.socket, "connect", connect)
    with recorded_writes() as writes:
        for name, arguments in (
            ("status", {}),
            ("tenants", {}),
            ("tenants", {"slug": "mcpa"}),
            ("tenants", {"slug": "mcpa", "version": 1}),
            ("incidents", {}),
            ("incidents", {"state": "closed"}),
            ("incidents", {"incident_id": str(alert.id)}),
        ):
            assert not is_error(mcp.call(name, arguments)), name
    assert calls == []
    # Lo único que puede escribir una llamada (C-01).
    allowed = ('"mcp_token"', "platform_cache", '"audit_event"')
    assert [sql for sql in writes if not any(table in sql for table in allowed)] == []
