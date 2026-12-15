"""The partial and expression indexes of the sweeps (`runtime/sweeps.py`, `ops/cases.py`,
`runtime/reconcile.py`): with sequential scans off, the planner can use them for the real
queries, so a tenant with a long history is not read whole every five minutes."""

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from django.db import connection
from django.db.models import QuerySet
from django.utils import timezone

from autobot.ops import cases
from autobot.runtime.models import InboundEvent, Notification, OutboundMessage
from autobot.runtime.sweeps import INBOUND_STUCK_AFTER, OUTBOUND_STUCK_AFTER
from autobot.tenancy.tx import tenant_tx

pytestmark = pytest.mark.django_db(databases=["default"])

NOW = timezone.now()
TENANT = uuid.uuid7()


def stuck_outbound() -> QuerySet[Any]:
    return (
        OutboundMessage.objects.select_for_update(skip_locked=True)
        .select_related("contact")
        .filter(status__in=["sending", "pending"], created_at__lt=NOW - OUTBOUND_STUCK_AFTER)
        .order_by("created_at")[:200]
    )


def stuck_inbound() -> QuerySet[Any]:
    return InboundEvent.objects.filter(
        status="pending", received_at__lt=NOW - INBOUND_STUCK_AFTER
    ).order_by("received_at")[:200]


def rejected() -> QuerySet[Any]:
    return (
        OutboundMessage.objects.annotate(case_at=cases._failed_at())
        .filter(status="failed", case_at__gt=NOW - timedelta(days=1))
        .values_list("channel", "last_error")
        .distinct()
        .order_by()
    )


def lost() -> QuerySet[Any]:
    return cases.lost_notices(Notification.objects.all(), NOW - timedelta(days=1)).values_list("id")


def expire_held() -> QuerySet[Any]:
    return Notification.objects.filter(status="held", created_at__lt=NOW - timedelta(days=2))


def release_held() -> QuerySet[Any]:
    return (
        Notification.objects.select_for_update().filter(status="held").order_by("created_at")[:500]
    )


@pytest.mark.parametrize(
    ("query", "index"),
    [
        (stuck_outbound, "outbound_live_idx"),
        (stuck_inbound, "inbound_pending_idx"),
        (rejected, "outbound_failed_idx"),
        (lost, "notification_lost_idx"),
        (expire_held, "notification_held_idx"),
        (release_held, "notification_held_idx"),
    ],
)
def test_the_query_can_use_its_index(query: Callable[[], QuerySet[Any]], index: str) -> None:
    with tenant_tx(TENANT), connection.cursor() as cursor:
        cursor.execute("SET LOCAL enable_seqscan = off")
        sql, params = query().query.sql_with_params()
        cursor.execute("EXPLAIN " + sql, params)
        plan = "\n".join(row[0] for row in cursor.fetchall())
    assert index in plan, plan
