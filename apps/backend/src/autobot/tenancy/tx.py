"""`tenant_tx`: the only way to set the tenant for RLS."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from django.db import connections, transaction

SET_TENANT = "SELECT set_config('app.tenant_id', %s, true)"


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
        with connections["default"].cursor() as cursor:
            cursor.execute(SET_TENANT, [str(tenant_id)])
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
