"""`tenant_tx`: the only way to set the tenant for RLS."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
from uuid import UUID

from django.db import connections, transaction

SET_TENANT = "SELECT set_config('app.tenant_id', %s, true)"
SET_TENANT_LIMITED = (
    "SELECT set_config('app.tenant_id', %s, true),"
    " set_config('statement_timeout', %s, true), set_config('lock_timeout', %s, true)"
)

# (statement_timeout, lock_timeout) the web request that stores a webhook update asks
# for. Set without any SQL (`autobot.channels.views.webhook_db_limits`); the next
# transaction applies it as a local setting, so the COMMIT undoes it.
request_db_limits: ContextVar[tuple[str, str] | None] = ContextVar(
    "request_db_limits", default=None
)


@contextmanager
def tenant_tx(tenant_id: UUID) -> Iterator[None]:
    """A short transaction on `default` (fp_app) in which only `tenant_id`'s rows exist.

    It cannot be nested (a durable atomic block): one transaction, one tenant. The setting
    is local to the transaction, so the COMMIT (or the ROLLBACK on an error) already
    undoes it and nothing stays on the connection, which the workers reuse between jobs.
    Only inside an outer transaction (a test one: the block is then a savepoint, and
    releasing it does not undo a SET LOCAL) is it also cleared explicitly on a
    successful exit, so code after the block sees no tenant.
    """
    with transaction.atomic(using="default", durable=True):
        limits = request_db_limits.get()
        with connections["default"].cursor() as cursor:
            if limits is None:
                cursor.execute(SET_TENANT, [str(tenant_id)])
            else:
                cursor.execute(SET_TENANT_LIMITED, [str(tenant_id), *limits])
        yield
        # On an error, or with the block marked for rollback, the rollback (even to a
        # savepoint) already undoes the local setting; a query would fail there. Neither
        # is the clearing needed when this block is the outermost one and ends in a real
        # COMMIT.
        conn = connections["default"]
        real_commit = conn.commit_on_exit and not conn.savepoint_ids
        if not conn.needs_rollback and not real_commit:
            with connections["default"].cursor() as cursor:
                cursor.execute(SET_TENANT, [""])
                if limits is not None:  # a savepoint: the local limits would outlive it
                    cursor.execute("RESET statement_timeout")
                    cursor.execute("RESET lock_timeout")


def apply_request_limits(cursor: Any) -> None:
    """For a transaction of a webhook request that does not go through `tenant_tx`:
    the same local limits, undone by its COMMIT. Nothing if the request asks for none."""
    limits = request_db_limits.get()
    if limits is not None:
        cursor.execute(
            "SELECT set_config('statement_timeout', %s, true),"
            " set_config('lock_timeout', %s, true)",
            list(limits),
        )
