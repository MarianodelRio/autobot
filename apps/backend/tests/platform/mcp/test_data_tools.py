"""AC-10: las herramientas `sql` y `schema`."""

import json
from typing import Any

import pytest
from django.db import connections

from autobot.db.grants import SENSITIVE_TABLES
from autobot.mcp.tools import sql as sql_tool
from autobot.ops.models import AuditEvent
from autobot.panel.services import query
from autobot.runtime.models import Contact
from autobot.tenancy.models import Tenant
from autobot.tenancy.tx import tenant_tx
from tests.helpers.integration import tg_tenant
from tests.platform.mcp.conftest import McpClient, is_error, text_of

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner", "readonly"])


# Never a short hex text: the mark of each response is random hex and could contain it.
CONTACT_A, CONTACT_B = "contacto-secreto-a", "contacto-secreto-b"


def data_of(response: Any) -> Any:
    assert not is_error(response), text_of(response)
    return json.loads(text_of(response).splitlines()[3])


def run(mcp: McpClient, statement: str, **arguments: Any) -> Any:
    return data_of(mcp.call("sql", {"query": statement, **arguments}))


def seed_contacts(tenants: Any) -> None:
    docs = tg_tenant("mcpa"), tg_tenant("mcpb")
    tenants(*docs)
    for doc, external_id in zip(docs, (CONTACT_A, CONTACT_B), strict=True):
        tenant = Tenant.objects.using("owner").get(pk=doc["id"])
        with tenant_tx(tenant.id):
            Contact.objects.create(tenant_id=tenant.id, channel="main", external_id=external_id)


def contacts() -> int:
    with connections["owner"].cursor() as cursor:
        cursor.execute("SELECT count(*) FROM contact")
        return int(cursor.fetchone()[0])


def test_select_runs_as_readonly_role(mcp: McpClient) -> None:
    data = run(mcp, "SELECT current_user AS quien, 2 AS n")
    assert [column["name"] for column in data["columns"]] == ["quien", "n"]
    assert data["rows"] == [["fp_readonly", 2]]
    assert data["truncated"] is False


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM contact",
        "UPDATE contact SET channel = 'x'",
        "TRUNCATE contact",
        "SELECT 1; DELETE FROM contact",
        "WITH gone AS (DELETE FROM contact RETURNING *) SELECT * FROM gone",
        "SELECT * INTO copia FROM contact",
        "SELECT set_config('transaction_read_only', 'off', true)",
    ],
)
def test_only_select(mcp: McpClient, tenants: Any, statement: str) -> None:
    seed_contacts(tenants)
    assert is_error(mcp.call("sql", {"query": statement}))
    assert contacts() == 2


@pytest.mark.parametrize("table", SENSITIVE_TABLES)
def test_sensitive_tables_are_not_readable(mcp: McpClient, table: str) -> None:
    response = mcp.call("sql", {"query": f"SELECT * FROM {table}"})
    assert is_error(response)
    assert "permission denied" in text_of(response)


def test_audited_as_the_token_user(mcp: McpClient, user: Any) -> None:
    run(mcp, "SELECT 1")
    event = AuditEvent.objects.using("owner").get(action="data.query")
    assert event.actor == f"mcp:{user.username}"
    assert event.details == {"sql": "SELECT 1"}


def test_audit_is_written_before_running(
    mcp: McpClient, user: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []

    def fetch(cursor: Any) -> Any:
        # Ya confirmada: se ve desde otra conexión mientras la consulta corre.
        events = AuditEvent.objects.using("owner").filter(action="data.query")
        seen.extend(event.actor for event in events)
        raise ValueError("fallo a mitad de consulta")

    monkeypatch.setattr(query, "_fetch", fetch)
    assert is_error(mcp.call("sql", {"query": "SELECT 1"}))
    assert seen == [f"mcp:{user.username}"]
    assert AuditEvent.objects.using("owner").filter(action="data.query").count() == 1


@pytest.mark.parametrize(
    ("total", "arguments", "returned", "truncated"),
    [
        (300, {}, 200, True),
        (200, {}, 200, False),
        (30, {"max_rows": 5}, 5, True),
        (1500, {"max_rows": 1000}, 1000, True),
    ],
)
def test_max_rows(
    mcp: McpClient,
    total: int,
    arguments: dict[str, Any],
    returned: int,
    truncated: bool,
) -> None:
    data = run(mcp, f"SELECT n FROM generate_series(1, {total}) AS n", **arguments)
    assert len(data["rows"]) == returned
    assert data["truncated"] is truncated


@pytest.mark.parametrize("max_rows", [0, 1001])
def test_max_rows_out_of_range(mcp: McpClient, max_rows: int) -> None:
    assert is_error(mcp.call("sql", {"query": "SELECT 1", "max_rows": max_rows}))


def test_tenant_scope(mcp: McpClient, tenants: Any) -> None:
    seed_contacts(tenants)
    statement = "SELECT external_id FROM contact ORDER BY external_id"
    assert run(mcp, statement)["rows"] == [[CONTACT_A], [CONTACT_B]]
    assert run(mcp, statement, tenant="mcpb")["rows"] == [[CONTACT_B]]
    response = mcp.call("sql", {"query": statement, "tenant": "nadie"})
    assert is_error(response)
    assert "nadie" in text_of(response)


def test_without_a_token_user_nothing_runs() -> None:
    with pytest.raises(LookupError):
        sql_tool.sql(sql_tool.SqlArguments(query="SELECT 1"))
    assert not AuditEvent.objects.using("owner").filter(action="data.query").exists()


def test_schema_lists_every_table(mcp: McpClient) -> None:
    data = data_of(mcp.call("schema"))
    tables = {table["name"]: table for table in data["tables"]}
    with connections["owner"].cursor() as cursor:
        cursor.execute(
            "SELECT c.relname, has_table_privilege('fp_readonly', c.oid, 'SELECT')"
            " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')"
        )
        expected = dict(cursor.fetchall())
    assert {name: table["readable"] for name, table in tables.items()} == expected
    assert tables["contact"]["readable"] is True
    assert tables["mcp_token"]["readable"] is False
    assert tables["contact"]["description"]


def test_schema_of_one_table(mcp: McpClient, tenants: Any) -> None:
    seed_contacts(tenants)
    response = mcp.call("schema", {"table": "contact"})
    data = data_of(response)
    columns = {column["name"]: column for column in data["columns"]}
    assert columns["id"]["primary_key"] is True
    assert columns["external_id"]["type"]
    assert data["readable"] is True
    assert any(relation["target"] == "tenant" for relation in data["outgoing"])
    assert any(relation["target"] == "contact" for relation in data["incoming"])
    assert "rows" not in data
    assert CONTACT_A not in text_of(response)


def test_schema_unknown_table(mcp: McpClient) -> None:
    response = mcp.call("schema", {"table": "no_existe"})
    assert is_error(response)
    assert "no_existe" in text_of(response)
