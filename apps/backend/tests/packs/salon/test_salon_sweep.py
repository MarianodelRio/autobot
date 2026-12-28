"""Actual outbox deduplication for the real calendar sweep."""

import time
from datetime import timedelta
from typing import Any

import pytest

from autobot.runtime import periodic
from autobot.runtime.models import Channel, Contact, OutboundMessage
from autobot.tenancy.tx import tenant_tx
from packs.salon.testing import CalendarEvent

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]


def test_reminder_sent_once_per_contact(salon_setup: Any) -> None:
    from django.utils import timezone

    setup, calendars = salon_setup
    tenant = setup(config={"reminders_enabled": True})
    now = timezone.now()
    with tenant_tx(tenant.id):
        main = Contact.objects.create(
            tenant_id=tenant.id, channel=Channel.MAIN, external_id="34600000001"
        )
    calendars.main.add(
        CalendarEvent(
            "same-id",
            "Corte - Lucía",
            "",
            now + timedelta(hours=24),
            now + timedelta(hours=24, minutes=30),
            private={"fp_key": "key", "fp_contact": str(main.id)},
        )
    )
    periodic.run_periodic(tenant.id, "calendar_sweep", int(time.time()))
    periodic.run_periodic(tenant.id, "calendar_sweep", int(time.time()))
    (row,) = OutboundMessage.objects.using("owner").all()
    assert (row.channel, row.contact_id) == ("main", main.id)


def test_onboarding_never_confirms_manuals(salon_setup: Any) -> None:
    from django.utils import timezone

    setup, calendars = salon_setup
    setup(
        status="onboarding",
        config={
            "manual_confirmations_enabled": True,
            "manual_confirmations_since": "2026-01-01T00:00:00+01:00",
        },
    )
    now = timezone.now()
    event = CalendarEvent(
        "manual",
        "Corte - Lucía",
        "Telefono: +34600000001",
        now + timedelta(days=1),
        now + timedelta(days=1, minutes=30),
        created=now,
    )
    calendars.main.add(event)
    assert periodic.dispatch("salon", "calendar_sweep", int(time.time())) == 0
    assert not OutboundMessage.objects.using("owner").exists()


def test_manual_inside_reminder_window_sends_single_reminder_across_sweeps(
    salon_setup: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.utils import timezone

    setup, calendars = salon_setup
    now = timezone.now()
    tenant = setup(
        config={
            "reminders_enabled": True,
            "reminder_window_hours": [23, 25],
            "manual_confirmations_enabled": True,
            "manual_confirmations_since": (now - timedelta(hours=1)).isoformat(),
        }
    )
    calendars.main.add(
        CalendarEvent(
            "manual-window",
            "Corte - Lucía",
            "Nombre: Lucía\nTelefono: +34600000001",
            now + timedelta(hours=24),
            now + timedelta(hours=24, minutes=30),
            created=now,
        )
    )
    periodic.run_periodic(tenant.id, "calendar_sweep", int(now.timestamp()))
    later = now + timedelta(hours=2)
    monkeypatch.setattr(timezone, "now", lambda: later)
    periodic.run_periodic(tenant.id, "calendar_sweep", int(later.timestamp()))
    (row,) = OutboundMessage.objects.using("owner").all()
    assert row.idem_key.startswith("reminder:manual-window:")
