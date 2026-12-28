from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from core.actions import SendProactive
from core.errors import PermanentError, TransientError
from core.idem import IdemKeys
from core.testing.harness import Conversation
from packs.salon.testing import CalendarEvent
from tests.packs.salon.test_config import configuration


def upcoming(
    salon: Conversation,
    *,
    manual: bool = False,
    created_hours_ago: int = 1,
    gcal_id: str = "upcoming",
) -> CalendarEvent:
    now = salon.clock.now()
    event = CalendarEvent(
        gcal_id,
        "Corte - Lucía",
        "Nombre: Lucía\nTelefono: +34600000001",
        now + timedelta(hours=24),
        now + timedelta(hours=24, minutes=30),
        created=now - timedelta(hours=created_hours_ago),
        private={} if manual else {"fp_contact": str(salon.contact.id), "fp_key": "booking"},
    )
    salon.calendar.add(event)
    return event


def test_reminder_keys_are_stable_across_sweeps(salon: Conversation) -> None:
    salon.config = configuration(reminders_enabled=True)
    upcoming(salon)
    first = salon.run_periodic("calendar_sweep")
    second = salon.run_periodic("calendar_sweep")
    assert len(first) == 1 and first == second
    assert salon.proactive[-1].idem_key.startswith("reminder:upcoming:")
    assert salon.proactive[-1].button_payloads == [
        "reminder_confirm:upcoming",
        "reminder_cancel:upcoming",
    ]
    assert salon.calendar.calls.count("list_events") == 2


def test_manual_confirmation_cutoff_and_status(salon: Conversation) -> None:
    salon.config = configuration(
        manual_confirmations_enabled=True,
        manual_confirmations_since=salon.clock.now() - timedelta(hours=2),
    )
    recent = upcoming(salon, manual=True)
    upcoming(salon, manual=True, created_hours_ago=3, gcal_id="old")
    if salon.channel == "telegram":
        assert salon.run_periodic("calendar_sweep") == []
        assert "patch_description" not in salon.calendar.calls
        return
    actions = salon.run_periodic("calendar_sweep")
    assert len(actions) == 1 and salon.proactive[-1].idem_key == "confirm:upcoming"
    assert "Estado: pendiente" in salon.calendar.events[recent.gcal_id].description
    assert "Estado:" not in salon.calendar.events["old"].description
    assert salon.run_periodic("calendar_sweep") == actions


def test_no_confirmation_nor_pending_marker_when_the_notice_would_be_born_expired(
    salon: Conversation,
) -> None:
    """A manual booking starting in under 30 minutes: its notice would expire at birth, so
    it is neither emitted nor is the event marked "pendiente" with nobody told."""
    salon.config = configuration(
        manual_confirmations_enabled=True,
        manual_confirmations_since=salon.clock.now() - timedelta(hours=2),
    )
    if salon.channel == "telegram":
        return  # manual confirmations are phone-only (WhatsApp)
    now = salon.clock.now()
    soon = upcoming(salon, manual=True, gcal_id="soon")
    salon.calendar.add(
        replace(soon, start=now + timedelta(minutes=20), end=now + timedelta(minutes=50))
    )
    upcoming(salon, manual=True, gcal_id="later")
    salon.run_periodic("calendar_sweep")
    assert [a.idem_key for a in salon.proactive] == ["confirm:later"]
    assert "Estado:" not in salon.calendar.events["soon"].description
    assert "Estado: pendiente" in salon.calendar.events["later"].description


def test_a_failed_patch_skips_that_appointment_not_the_whole_sweep(
    salon: Conversation,
) -> None:
    salon.config = configuration(
        manual_confirmations_enabled=True,
        manual_confirmations_since=salon.clock.now() - timedelta(hours=2),
    )
    if salon.channel == "telegram":
        return  # manual confirmations are phone-only (WhatsApp)
    upcoming(salon, manual=True, gcal_id="fails")
    upcoming(salon, manual=True, gcal_id="ok")
    salon.calendar.fail("patch_description", TransientError("offline"))
    salon.run_periodic("calendar_sweep")
    assert {a.idem_key for a in salon.proactive} == {"confirm:fails", "confirm:ok"}
    assert "Estado:" not in salon.calendar.events["fails"].description
    assert "Estado: pendiente" in salon.calendar.events["ok"].description


def test_confirmed_manual_status_is_preserved(salon: Conversation) -> None:
    salon.config = configuration(
        manual_confirmations_enabled=True,
        manual_confirmations_since=salon.clock.now() - timedelta(hours=2),
    )
    event = upcoming(salon, manual=True)
    salon.calendar.add(replace(event, description=event.description + "\nEstado: confirmada"))
    salon.run_periodic("calendar_sweep")
    assert "patch_description" not in salon.calendar.calls


def test_blocks_all_day_cancelled_and_outside_window_are_ignored(salon: Conversation) -> None:
    salon.config = configuration(reminders_enabled=True)
    event = upcoming(salon)
    salon.calendar.add(replace(event, gcal_id="block", private={}, description=""))
    salon.calendar.add(replace(event, gcal_id="all-day", all_day=True))
    salon.calendar.add(replace(event, gcal_id="cancelled", status="cancelled"))
    salon.calendar.add(replace(event, gcal_id="later", start=event.start + timedelta(hours=3)))
    assert len(salon.run_periodic("calendar_sweep")) == 1


def test_invalid_contact_and_long_callback_are_skipped(salon: Conversation) -> None:
    salon.config = configuration(reminders_enabled=True)
    event = upcoming(salon)
    salon.calendar.add(replace(event, private={"fp_key": "key", "fp_contact": "invalid"}))
    upcoming(salon, gcal_id="a" * 100)
    assert salon.run_periodic("calendar_sweep") == []


def test_disabled_sweep_does_no_io(salon: Conversation) -> None:
    assert salon.run_periodic("calendar_sweep") == []
    assert salon.calendar.calls == []


def test_health_reports_access_failure_without_error_details(salon: Conversation) -> None:
    assert salon.pack.health is not None
    ctx = salon._context(None, {}, IdemKeys(None))
    assert salon.pack.health(ctx) == []
    assert salon.calendar.calls == ["check_access", "check_write_access", "calendar_timezone"]

    salon.calendar.calls.clear()
    salon.calendar.fail("check_access", PermanentError("credential-value-must-not-appear"))
    (issue,) = salon.pack.health(ctx)
    assert issue.code == "calendar_unavailable"
    assert issue.severity == "🔴"
    assert "credential" not in issue.message
    assert salon.calendar.calls == ["check_access"]


def test_health_distinguishes_read_only_transient_write_and_timezone_mismatch(
    salon: Conversation,
) -> None:
    assert salon.pack.health is not None
    ctx = salon._context(None, {}, IdemKeys(None))

    salon.calendar.fail("check_write_access", PermanentError("403 forbidden secret"))
    (issue,) = salon.pack.health(ctx)
    assert issue.code == "calendar_read_only"
    assert issue.severity == "🔴"
    assert "403" not in issue.message and "secret" not in issue.message

    salon.calendar.fail("check_write_access", TransientError("timeout secret"))
    (issue,) = salon.pack.health(ctx)
    assert issue.code == "calendar_unavailable"
    assert issue.severity == "🔴"
    assert "timeout" not in issue.message

    salon.calendar.timezone = "UTC"
    (issue,) = salon.pack.health(ctx)
    assert issue.code == "calendar_timezone_mismatch"
    assert issue.severity == "🟡"


def test_manual_created_inside_reminder_window_sends_only_reminder_across_sweeps(
    salon: Conversation,
) -> None:
    """A manual booking created with 24 h lead time under [23, 25] gets only the
    reminder on the first sweep, and never a confirmation on a later sweep once it drops
    below 23 h."""
    salon.config = configuration(
        reminders_enabled=True,
        reminder_window_hours=(23, 25),
        manual_confirmations_enabled=True,
        manual_confirmations_since=salon.clock.now() - timedelta(hours=2),
    )
    now = salon.clock.now()
    event = CalendarEvent(
        "manual-24h",
        "Corte - Lucía",
        "Nombre: Lucía\nTelefono: +34600000001",
        now + timedelta(hours=24),
        now + timedelta(hours=24, minutes=30),
        created=now,
        private={},
    )
    salon.calendar.add(event)

    first = salon.run_periodic("calendar_sweep")
    assert [a.idem_key for a in first if isinstance(a, SendProactive)] == [
        f"reminder:manual-24h:{event.start.isoformat()}"
    ]
    assert "Estado:" not in salon.calendar.events["manual-24h"].description

    # Two hours later (22 h left, below reminder_window_hours[0]): still no confirmation.
    salon.clock.advance(hours=2)
    second = salon.run_periodic("calendar_sweep")
    assert second == []
    assert "Estado:" not in salon.calendar.events["manual-24h"].description


@pytest.mark.parametrize("lead_hours", [10.0, 23.1])
def test_manual_created_below_effective_reminder_floor_still_gets_confirmation(
    salon: Conversation, lead_hours: float
) -> None:
    """Manual bookings created with less lead than reminder_window_hours[0] + 0.25 h
    still receive confirmacion_cita (when WhatsApp phone recipients are available)."""
    salon.config = configuration(
        reminders_enabled=True,
        reminder_window_hours=(23, 25),
        manual_confirmations_enabled=True,
        manual_confirmations_since=salon.clock.now() - timedelta(hours=2),
    )
    if salon.channel == "telegram":
        return
    now = salon.clock.now()
    event = CalendarEvent(
        "manual-short",
        "Corte - Lucía",
        "Nombre: Lucía\nTelefono: +34600000001",
        now + timedelta(hours=lead_hours),
        now + timedelta(hours=lead_hours, minutes=30),
        created=now,
        private={},
    )
    salon.calendar.add(event)
    actions = salon.run_periodic("calendar_sweep")
    keys = [a.idem_key for a in actions if isinstance(a, SendProactive)]
    assert "confirm:manual-short" in keys


def test_sweep_read_window_covers_manual_90_days_and_wide_reminder_window(
    salon: Conversation,
) -> None:
    now = salon.clock.now()
    salon.config = configuration(
        booking_window_days=14,
        reminders_enabled=True,
        reminder_window_hours=(23, 40 * 24),
        manual_confirmations_enabled=True,
        manual_confirmations_since=now - timedelta(hours=1),
    )
    salon.calendar.add(
        CalendarEvent(
            "far-reminder",
            "Corte - Ana",
            "",
            now + timedelta(days=38),
            now + timedelta(days=38, minutes=30),
            private={"fp_contact": str(salon.contact.id), "fp_key": "booking"},
        )
    )
    salon.calendar.add(
        CalendarEvent(
            "far-manual",
            "Corte - Lucía",
            "Nombre: Lucía\nTelefono: +34600000001",
            now + timedelta(days=60),
            now + timedelta(days=60, minutes=30),
            created=now,
            private={},
        )
    )
    actions = salon.run_periodic("calendar_sweep")
    keys = {a.idem_key for a in actions if isinstance(a, SendProactive)}
    assert any(k.startswith("reminder:far-reminder:") for k in keys)
    if salon.channel == "whatsapp":
        assert "confirm:far-manual" in keys


def test_reminder_skipped_when_born_expired(salon: Conversation) -> None:
    salon.config = configuration(reminders_enabled=True, reminder_window_hours=(0, 2))
    now = salon.clock.now()
    salon.calendar.add(
        CalendarEvent(
            "too-soon",
            "Corte - Lucía",
            "",
            now + timedelta(minutes=20),
            now + timedelta(minutes=50),
            private={"fp_contact": str(salon.contact.id), "fp_key": "booking"},
        )
    )
    assert salon.run_periodic("calendar_sweep") == []


def test_template_params_sanitize_name_and_lowercase_weekday(salon: Conversation) -> None:
    salon.config = configuration(
        reminders_enabled=False,
        manual_confirmations_enabled=True,
        manual_confirmations_since=salon.clock.now() - timedelta(hours=2),
    )
    if salon.channel == "telegram":
        return
    now = salon.clock.now()
    salon.calendar.add(
        CalendarEvent(
            "dirty-name",
            "Corte - Ana",
            "Nombre:   Ana\t\tMaría   López  \nTelefono: +34600000001",
            now + timedelta(hours=10),
            now + timedelta(hours=10, minutes=30),
            created=now,
            private={},
        )
    )
    (action,) = salon.run_periodic("calendar_sweep")
    assert isinstance(action, SendProactive)
    assert action.params[0] == "Ana María López"
    assert action.params[1] == action.params[1].lower()


def test_reminders_and_confirmations_stop_being_useful_30_minutes_before_the_start(
    salon: Conversation,
) -> None:
    salon.config = configuration(reminders_enabled=True)
    event = upcoming(salon)
    (reminder,) = salon.run_periodic("calendar_sweep")
    assert isinstance(reminder, SendProactive)
    assert reminder.not_after == event.start - timedelta(minutes=30)
    assert reminder.not_after.utcoffset() is not None  # aware: the platform compares it with UTC


@pytest.mark.parametrize(
    ("local_start", "expected_utc"),
    [
        # Spring forward, Sunday 28 March 2027: 02:00 CET becomes 03:00 CEST. 03:15 local
        # is 01:15 UTC; thirty minutes earlier is 00:45 UTC (01:45 CET), not "02:45 local",
        # which does not exist.
        (datetime(2027, 3, 28, 3, 15, tzinfo=ZoneInfo("Europe/Madrid")), "2027-03-28T00:45"),
        # Fall back, Sunday 31 October 2027: 03:00 CEST becomes 02:00 CET. The first 02:15
        # (CEST, 00:15 UTC) minus thirty minutes is 23:45 UTC the day before.
        (
            datetime(2027, 10, 31, 2, 15, tzinfo=ZoneInfo("Europe/Madrid"), fold=0),
            "2027-10-30T23:45",
        ),
        # The second 02:15 (CET, 01:15 UTC) is an hour later: 00:45 UTC.
        (
            datetime(2027, 10, 31, 2, 15, tzinfo=ZoneInfo("Europe/Madrid"), fold=1),
            "2027-10-31T00:45",
        ),
    ],
)
def test_not_after_is_computed_in_utc_across_the_dst_nights(
    salon: Conversation, local_start: datetime, expected_utc: str
) -> None:
    salon.config = configuration(reminders_enabled=True)
    salon.clock.set(local_start - timedelta(hours=24))
    salon.calendar.add(
        CalendarEvent(
            "dst",
            "Corte - Lucía",
            "",
            local_start,
            local_start + timedelta(minutes=30),
            private={"fp_contact": str(salon.contact.id), "fp_key": "booking"},
        )
    )
    (reminder,) = salon.run_periodic("calendar_sweep")
    assert isinstance(reminder, SendProactive) and reminder.not_after is not None
    assert reminder.not_after.astimezone(UTC).strftime("%Y-%m-%dT%H:%M") == expected_utc
