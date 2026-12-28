"""Índices parciales y de expresión de las barridas (`runtime/sweeps.py`, `ops/cases.py`,
`runtime/reconcile.py`): con un historial largo de filas terminadas y estadísticas al día,
el planificador elige el índice parcial de cada consulta real sin recorrer todo el historial
del negocio."""

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from django.db import connection, connections
from django.db.models import QuerySet
from django.utils import timezone

from autobot.ops import cases
from autobot.runtime.models import Contact, InboundEvent, Notification, OutboundMessage
from autobot.runtime.sweeps import INBOUND_STUCK_AFTER, OUTBOUND_STUCK_AFTER
from autobot.tenancy.models import Tenant
from autobot.tenancy.tx import tenant_tx

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner"])

NOW = timezone.now()
HISTORIAL_FILAS = 5000
HACE_CINCO_DIAS = NOW - timedelta(days=5)


def _sembrar_historial(tabla: str) -> uuid.UUID:
    """Crea un negocio con un historial de filas terminadas en `tabla` y ejecuta
    `ANALYZE` como `owner` para que el planificador tenga estadísticas reales."""
    tenant = Tenant.objects.using("owner").create(
        id=uuid.uuid7(),
        slug="indices-barridos",
        name="Negocio prueba",
        pack="bus",
        status=Tenant.Status.ACTIVE,
        timezone="Europe/Madrid",
        synced_at=NOW,
    )
    with connections["owner"].cursor() as cursor:
        if tabla == "outbound_message":
            contact = Contact.objects.using("owner").create(
                tenant=tenant, channel="main", external_id="ext-1"
            )
            cursor.execute(
                """INSERT INTO outbound_message(
                    id, tenant_id, contact_id, channel, idem_key, kind, status, created_at, sent_at
                )
                SELECT gen_random_uuid(), %s, %s, 'main', 'seed-' || g, 'reply', 'sent', %s, %s
                FROM generate_series(1, %s) AS g""",
                [tenant.id, contact.id, HACE_CINCO_DIAS, HACE_CINCO_DIAS, HISTORIAL_FILAS],
            )
            cursor.execute("ANALYZE outbound_message")
        elif tabla == "inbound_event":
            cursor.execute(
                """INSERT INTO inbound_event(
                    id, tenant_id, channel, kind, provider_event_id, status, received_at
                )
                SELECT gen_random_uuid(), %s, 'main', 'message', 'seed-' || g, 'done', %s
                FROM generate_series(1, %s) AS g""",
                [tenant.id, HACE_CINCO_DIAS, HISTORIAL_FILAS],
            )
            cursor.execute("ANALYZE inbound_event")
        elif tabla == "notification":
            cursor.execute(
                """INSERT INTO notification(
                    id, tenant_id, idem_key, kind, text, status, created_at
                )
                SELECT gen_random_uuid(), %s, 'seed-' || g, 'booking_created', '', 'sent', %s
                FROM generate_series(1, %s) AS g""",
                [tenant.id, HACE_CINCO_DIAS, HISTORIAL_FILAS],
            )
            cursor.execute("ANALYZE notification")
        else:
            raise ValueError(f"tabla desconocida: {tabla}")
    return tenant.id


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
    ("query", "tabla", "index"),
    [
        (stuck_outbound, "outbound_message", "outbound_live_idx"),
        (stuck_inbound, "inbound_event", "inbound_pending_idx"),
        (rejected, "outbound_message", "outbound_failed_idx"),
        (lost, "notification", "notification_lost_idx"),
        (expire_held, "notification", "notification_held_idx"),
        (release_held, "notification", "notification_held_idx"),
    ],
)
def test_the_query_can_use_its_index(
    query: Callable[[], QuerySet[Any]], tabla: str, index: str
) -> None:
    tenant_id = _sembrar_historial(tabla)
    with tenant_tx(tenant_id), connection.cursor() as cursor:
        sql, params = query().query.sql_with_params()
        cursor.execute("EXPLAIN " + sql, params)
        plan = "\n".join(row[0] for row in cursor.fetchall())
    assert index in plan, plan
