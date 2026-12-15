"""Catalogue and masking against the real PostgreSQL schema."""

from typing import Any

import pytest
from django.core.cache import cache
from django.db import connections
from django.test.utils import CaptureQueriesContext

from autobot.db.grants import SENSITIVE_TABLES
from autobot.ops.models import AuditEvent
from autobot.panel.errors import ApiError
from autobot.panel.services import catalog
from autobot.runtime.models import DemoInvite, OwnerLink
from autobot.tenancy.models import Tenant
from tests.helpers.integration import tg_tenant
from tests.platform.panel.conftest import get

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner"])


def test_all_real_tables_are_documented() -> None:
    with connections["owner"].cursor() as cursor:
        tables = set(connections["owner"].introspection.table_names(cursor))
    assert set(catalog.CATALOG) == tables


def test_permissions_are_reapplied() -> None:
    from autobot.db.grants import apply

    apply(connections["owner"])
    with connections["owner"].cursor() as cursor:
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            cursor.execute(
                "SELECT has_table_privilege(%s, %s, %s)", ["fp_app", "auth_user", privilege]
            )
            assert cursor.fetchone() == (False,)
        cursor.execute(
            "SELECT has_table_privilege(%s, %s, %s)",
            ["fp_owner", "auth_user", "SELECT,INSERT,UPDATE,DELETE"],
        )
        assert cursor.fetchone() == (True,)


def test_catalog_and_seven_hidden_columns(authed_client: Any, tenants: Any) -> None:
    doc = tg_tenant()
    tenants(doc)
    tenant = Tenant.objects.using("owner").get(pk=doc["id"])
    OwnerLink.objects.using("owner").create(tenant=tenant, invite_hash="hidden-hash")
    DemoInvite.objects.using("owner").create(code="HIDDEN-CODE", created_by="tester")
    cache.set("test-catalog", "hidden-cache", 60)
    response = get(authed_client, "data/tables")
    assert response.status_code == 200, response.content
    tables = {row["name"]: row for row in response.json()}
    assert set(tables) == set(catalog.CATALOG)
    assert tables["contact"]["rls"]
    assert tables["tenant"]["row_count"] >= 1
    assert any(r["source"] == "contact" for r in tables["tenant"]["incoming"])
    # The list only counts; the per-client breakdown is the detail of one table.
    assert tables["tenant_secret"]["rows_by_tenant"] == []
    detail = get(authed_client, "data/tables/tenant_secret").json()
    assert detail["rows_by_tenant"]
    assert detail["row_count"] == sum(row["count"] for row in detail["rows_by_tenant"])
    for table, field in catalog.HIDDEN_COLUMNS:
        result = get(authed_client, f"data/tables/{table}")
        assert result.status_code == 200, result.content
        data = result.json()
        index = next(i for i, column in enumerate(data["columns"]) if column["name"] == field)
        assert data["columns"][index]["hidden"]
        if table in SENSITIVE_TABLES:
            assert data["rows"] == [], table
        elif data["rows"]:
            assert all(row[index] == "<oculto>" for row in data["rows"])
    assert get(authed_client, "data/tables/does_not_exist").status_code == 404


def test_unknown_table_and_binary_preview(
    authed_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with connections["owner"].cursor() as cursor:
        cursor.execute(
            "CREATE TABLE catalog_test_preview "
            "(id bigint PRIMARY KEY, created_at timestamptz, data bytea)"
        )
        try:
            cursor.execute(
                "INSERT INTO catalog_test_preview VALUES "
                "(1, '2026-01-01Z', %s), (2, '2026-02-01Z', %s)",
                [b"abc", b"12345"],
            )
            cursor.execute(
                "INSERT INTO catalog_test_preview SELECT i, '2025-01-01Z', NULL "
                "FROM generate_series(3, 25) AS i"
            )
            listed = get(authed_client, "data/tables").json()
            assert (
                next(row for row in listed if row["name"] == "catalog_test_preview")["group"]
                == "Sin catalogar"
            )
            assert get(authed_client, "data/tables/catalog_test_preview").status_code == 404
            monkeypatch.setitem(
                catalog.CATALOG,
                "catalog_test_preview",
                catalog.TableDoc("Prueba", "Prueba", "Prueba", "Prueba", False),
            )
            detail = get(authed_client, "data/tables/catalog_test_preview").json()
            assert len(detail["rows"]) == 20
            assert [row[0] for row in detail["rows"][:2]] == [2, 1]
            assert [row[2] for row in detail["rows"][:2]] == ["<5 bytes>", "<3 bytes>"]
        finally:
            cursor.execute("DROP TABLE catalog_test_preview")


def test_table_detail_is_audited_even_on_error(
    authed_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A query that errors (a CAST that leaks a value through the driver's message,
    for instance) must still leave a trace: the audit is recorded before running it."""
    monkeypatch.setattr(
        catalog,
        "_columns",
        lambda name: [
            {
                "name": "does_not_exist",
                "type": "text",
                "nullable": True,
                "primary_key": False,
                "description": "",
                "hidden": False,
            }
        ],
    )
    with pytest.raises(ApiError):
        catalog.table_detail("tenant", actor="operator")
    event = AuditEvent.objects.using("owner").filter(action="data.table").latest("at")
    assert event.actor == "operator"
    assert event.details["table"] == "tenant"


def test_uncatalogued_name_with_quote(authed_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    with connections["owner"].cursor() as cursor:
        cursor.execute('CREATE TABLE "catalog_""quoted" (id integer)')
        try:
            cursor.execute('INSERT INTO "catalog_""quoted" VALUES (1), (3), (2)')
            response = get(authed_client, "data/tables")
            assert response.status_code == 200
            table = next(row for row in response.json() if row["name"] == 'catalog_"quoted')
            assert table["group"] == "Sin catalogar"
            # The fallback order is the primary key when no date field exists.
            cursor.execute('ALTER TABLE "catalog_""quoted" ADD PRIMARY KEY (id)')
            monkeypatch.setitem(
                catalog.CATALOG,
                'catalog_"quoted',
                catalog.TableDoc("Prueba", "Prueba", "Prueba", "Prueba", False),
            )
            detail = catalog.table_detail('catalog_"quoted', actor="panel")
            assert [row[0] for row in detail.rows] == [3, 2, 1]
            assert detail.row_count == 3 and not detail.approx
            estimated = catalog._stats('catalog_"quoted', {"estimate": 100000, "bytes": 1}, [], {})
            assert estimated["row_count"] == 100000 and estimated["approx"]
        finally:
            cursor.execute('DROP TABLE "catalog_""quoted"')


def test_sensitive_tables_show_no_rows_and_payload_columns_are_hidden(
    authed_client: Any, tenants: Any
) -> None:
    tenants(tg_tenant())
    AuditEvent.objects.using("owner").create(
        actor="x", action="data.query", summary="s", details={"sql": "SELECT 'secret-phone'"}
    )
    for table in SENSITIVE_TABLES:
        response = get(authed_client, f"data/tables/{table}")
        assert response.status_code == 200, (table, response.content)
        assert response.json()["rows"] == [], table
    for table, column in [
        ("inbound_event", "payload"),
        ("outbound_message", "payload"),
        ("demo_event", "payload"),
        ("owner_event", "payload"),
        ("notification", "text"),
        ("conversation", "state"),
    ]:
        assert (table, column) in catalog.HIDDEN_COLUMNS
        columns = get(authed_client, f"data/tables/{table}").json()["columns"]
        assert next(c for c in columns if c["name"] == column)["hidden"]


def test_table_list_reads_the_catalog_once_and_does_not_group_by_client(
    authed_client: Any,
) -> None:
    with CaptureQueriesContext(connections["owner"]) as captured:
        assert get(authed_client, "data/tables").status_code == 200
    sql = [query["sql"] for query in captured.captured_queries]
    assert sum("format_type" in query for query in sql) == 1
    assert not any("GROUP BY tenant_id" in query for query in sql)
