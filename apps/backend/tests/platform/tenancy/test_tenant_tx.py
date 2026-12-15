"""`tenant_tx` leaves no tenant set on the connection once the block ends, and the
exit clearing is only skipped when the block ends in a real COMMIT or ROLLBACK."""

from contextlib import AbstractContextManager
from uuid import uuid4

import pytest
from django.db import connections

from autobot.tenancy.tx import tenant_tx


def current_tenant() -> str | None:
    with connections["default"].cursor() as cursor:
        cursor.execute("SELECT current_setting('app.tenant_id', true)")
        value: str | None = cursor.fetchone()[0]
        return value


def statements_of(block: AbstractContextManager[None]) -> list[str]:
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connections["default"]) as captured, block:
        pass
    return [q["sql"] for q in captured.captured_queries]


@pytest.mark.django_db(transaction=True, databases=["default", "owner"])
def test_a_real_commit_clears_the_tenant_without_a_second_statement() -> None:
    tenant = uuid4()
    sql = statements_of(tenant_tx(tenant))
    assert sum("set_config" in s for s in sql) == 1  # only the entry one
    assert current_tenant() in ("", None)


@pytest.mark.django_db(transaction=True, databases=["default", "owner"])
def test_an_error_leaves_no_tenant_on_the_connection() -> None:
    with pytest.raises(RuntimeError), tenant_tx(uuid4()):
        assert current_tenant() not in ("", None)
        raise RuntimeError("boom")
    assert current_tenant() in ("", None)


@pytest.mark.django_db(transaction=True, databases=["default", "owner"])
def test_a_connection_reused_by_the_next_block_does_not_see_the_previous_tenant() -> None:
    first, second = uuid4(), uuid4()
    with tenant_tx(first):
        pass
    with tenant_tx(second):
        assert current_tenant() == str(second)
    assert current_tenant() in ("", None)


@pytest.mark.django_db(databases=["default", "owner"])
def test_inside_an_outer_test_transaction_it_still_clears_explicitly() -> None:
    """A savepoint's RELEASE does not undo SET LOCAL, so the clearing must stay here."""
    tenant = uuid4()
    sql = statements_of(tenant_tx(tenant))
    assert sum("set_config" in s for s in sql) == 2
    assert current_tenant() in ("", None)
