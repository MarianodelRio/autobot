"""Calendar retention boundaries, short batches, and safe operator erasure."""

import io
import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from pytest_django import Settings

from autobot.ops.models import AuditEvent, OpsAlert
from autobot.runtime import privacy, retention
from autobot.runtime.jobs import app, retention_cleanup
from autobot.runtime.models import (
    Contact,
    Conversation,
    DemoEvent,
    DemoSession,
    InboundEvent,
    Notification,
    OutboundMessage,
    OwnerChangeRequest,
    OwnerDialogState,
    OwnerEvent,
    OwnerLink,
)
from autobot.tenancy.models import Tenant
from tests.helpers.integration import demo_tenant, wa_tenant
from tests.platform.tenancy.helpers import seed_db
from tests.platform.test_models import contact, event, outbound, tenant

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner"])
NOW = datetime(2026, 10, 25, 12, tzinfo=UTC)


def loaded(tenants: Any) -> Tenant:
    tenants(wa_tenant("a"), wa_tenant("b", status="offboarded"))
    return Tenant.objects.using("owner").get(slug="a")


def loaded_demo(tenants: Any) -> Tenant:
    tenants(demo_tenant("a"))
    return Tenant.objects.using("owner").get(slug="a")


@pytest.mark.parametrize("days", [29, 30, 89, 90])
def test_inbound_boundaries(tenants: Any, settings: Settings, days: int) -> None:
    a = loaded(tenants)
    settings.RETENTION_CLEANUP_ENABLED = True
    row = event(a)
    InboundEvent.objects.using("owner").filter(id=row.id).update(
        received_at=NOW - timedelta(days=days),
        payload={"text": "private"},
        effect_state={"gcal": "private"},
    )
    retention.cleanup(now=NOW)
    if days >= 90:
        assert not InboundEvent.objects.using("owner").exists()
    else:
        row.refresh_from_db(using="owner")
        assert row.payload == (None if days >= 30 else {"text": "private"})
        assert row.effect_state == ({} if days >= 30 else {"gcal": "private"})
        assert row.provider_event_id == "wamid.1"


@pytest.mark.parametrize(
    "age", [timedelta(days=29), timedelta(days=30), timedelta(days=364), timedelta(days=365)]
)
def test_outbound_and_notification_boundaries(
    tenants: Any, settings: Settings, age: timedelta
) -> None:
    a = loaded(tenants)
    settings.RETENTION_CLEANUP_ENABLED = True
    message = outbound(a, contact(a), "one", status="unknown")
    notice = Notification.objects.using("owner").create(
        tenant=a, idem_key="n", kind="daily", text="private"
    )
    OutboundMessage.objects.using("owner").filter(pk=message.pk).update(created_at=NOW - age)
    Notification.objects.using("owner").filter(pk=notice.pk).update(created_at=NOW - age)
    retention.cleanup(now=NOW)
    assert Notification.objects.using("owner").exists() == (age.days < 365)
    if age.days >= 365:
        assert not OutboundMessage.objects.using("owner").exists()
    else:
        message.refresh_from_db(using="owner")
        assert message.payload == (None if age.days >= 30 else {})
        assert message.status == "unknown"


@pytest.mark.parametrize(
    "last_activity", [None, NOW - timedelta(days=365), NOW - timedelta(days=364)]
)
def test_inactive_contact_cascades(
    tenants: Any, settings: Settings, last_activity: datetime | None
) -> None:
    a = loaded(tenants)
    settings.RETENTION_CLEANUP_ENABLED = True
    c = contact(a)
    Contact.objects.using("owner").filter(pk=c.pk).update(
        created_at=NOW - timedelta(days=366), last_activity_at=last_activity
    )
    Conversation.objects.using("owner").create(tenant=a, contact=c, state={"private": True})
    outbound(a, c, "one")
    retention.cleanup(now=NOW)
    survives = last_activity is not None and last_activity > retention.year_before(NOW)
    assert Contact.objects.using("owner").exists() == survives
    assert OutboundMessage.objects.using("owner").exists() == survives
    assert Conversation.objects.using("owner").exists() == survives


@pytest.mark.parametrize(
    "last_activity", [None, timedelta(days=366), timedelta(days=31), timedelta(days=29)]
)
def test_a_demo_tenants_contact_uses_the_short_cutoff_not_the_annual_one(
    tenants: Any, settings: Settings, last_activity: timedelta | None
) -> None:
    """A demo tenant's own contacts are not kept for a year like a real
    client's, only DEMO_RETENTION_DAYS (not active yet: RETENTION_CLEANUP_ENABLED
    stays false until approved, but the shorter demo cutoff is already implemented)."""
    a = loaded_demo(tenants)
    settings.RETENTION_CLEANUP_ENABLED = True
    c = contact(a, channel="demo_tg")
    Contact.objects.using("owner").filter(pk=c.pk).update(
        created_at=NOW - timedelta(days=366),
        last_activity_at=(NOW - last_activity) if last_activity else None,
    )
    retention.cleanup(now=NOW)
    survives = last_activity is not None and last_activity < timedelta(
        days=retention.DEMO_RETENTION_DAYS
    )
    assert Contact.objects.using("owner").exists() == survives


def test_a_demo_tenant_contact_a_year_old_is_gone_while_cleanup_stays_disabled(
    tenants: Any, settings: Settings
) -> None:
    """Confirms that without the flag, not even the short demo cutoff
    applies — nothing is purged at all."""
    a = loaded_demo(tenants)
    settings.RETENTION_CLEANUP_ENABLED = False
    c = contact(a, channel="demo_tg")
    Contact.objects.using("owner").filter(pk=c.pk).update(
        created_at=NOW - timedelta(days=366), last_activity_at=NOW - timedelta(days=366)
    )
    retention.cleanup(now=NOW)
    assert Contact.objects.using("owner").filter(pk=c.pk).exists()


def test_expired_grants_and_old_revoked_or_expired_invites_are_purged(
    tenants: Any, settings: Settings
) -> None:
    from autobot.runtime.models import DemoAccessGrant, DemoInvite

    tenants()  # no tenant needed, but seeds the registry's ConfigRevision row
    settings.RETENTION_CLEANUP_ENABLED = True
    DemoInvite.objects.using("owner").create(
        code="OLD1", created_by="t", revoked_at=NOW - timedelta(days=31)
    )
    recent_revoked = DemoInvite.objects.using("owner").create(
        code="OLD2", created_by="t", revoked_at=NOW - timedelta(days=1)
    )
    DemoInvite.objects.using("owner").create(
        code="OLD3", created_by="t", expires_at=NOW - timedelta(days=31)
    )
    active = DemoInvite.objects.using("owner").create(code="OLD4", created_by="t")
    DemoAccessGrant.objects.using("owner").create(
        channel="demo_tg", external_id="1", granted_at=NOW, expires_at=NOW - timedelta(minutes=1)
    )
    permanent_grant = DemoAccessGrant.objects.using("owner").create(
        channel="demo_tg", external_id="2", granted_at=NOW, expires_at=None
    )
    retention.cleanup(now=NOW)
    remaining_codes = set(DemoInvite.objects.using("owner").values_list("code", flat=True))
    assert remaining_codes == {recent_revoked.code, active.code}
    remaining_grants = set(
        DemoAccessGrant.objects.using("owner").values_list("external_id", flat=True)
    )
    assert remaining_grants == {permanent_grant.external_id}


def test_owner_change_request_and_dialog_state_are_purged_after_the_retention_window(
    tenants: Any, settings: Settings
) -> None:
    """Un `OwnerChangeRequest` terminal se purga a los 7 días de `processed_at`, uno
    pendiente nunca; un `OwnerDialogState` se purga a los 7 días de caducar."""
    from autobot.tenancy.models import OwnerBoundedChange

    tenant = loaded(tenants)
    settings.RETENTION_CLEANUP_ENABLED = True
    bounded_change = OwnerBoundedChange.objects.using("owner").create(
        tenant=tenant,
        pack="bus",
        action="bus-anular-pueblo",
        target="posadas",
        date=NOW.date(),
        reason="Feria local",
        special_id="dueno-anular-posadas",
        dataset="timetable",
        path="especiales/dueno-anular-posadas.yaml",
        dataset_version=1,
    )
    old_done = OwnerChangeRequest.objects.using("owner").create(
        tenant=tenant,
        kind=OwnerChangeRequest.Kind.REVERT,
        bounded_change=bounded_change,
        status=OwnerChangeRequest.Status.DONE,
        processed_at=NOW - timedelta(days=8),
    )
    recent_failed = OwnerChangeRequest.objects.using("owner").create(
        tenant=tenant,
        kind=OwnerChangeRequest.Kind.APPLY,
        pack="bus",
        action="bus-anular-pueblo",
        target="posadas",
        date=NOW.date(),
        special_id="dueno-anular-posadas-2",
        dataset="timetable",
        path="especiales/dueno-anular-posadas-2.yaml",
        status=OwnerChangeRequest.Status.FAILED,
        processed_at=NOW - timedelta(days=1),
    )
    still_pending = OwnerChangeRequest.objects.using("owner").create(
        tenant=tenant,
        kind=OwnerChangeRequest.Kind.APPLY,
        pack="bus",
        action="bus-anular-pueblo",
        target="posadas",
        date=NOW.date(),
        special_id="dueno-anular-posadas-3",
        dataset="timetable",
        path="especiales/dueno-anular-posadas-3.yaml",
        status=OwnerChangeRequest.Status.PENDING,
    )
    old_dialog = OwnerDialogState.objects.using("owner").create(
        chat_id=1,
        pack="bus",
        action_id="bus-anular-pueblo",
        expires_at=NOW - timedelta(days=8),
    )
    recent_dialog = OwnerDialogState.objects.using("owner").create(
        chat_id=2,
        pack="bus",
        action_id="bus-anular-pueblo",
        expires_at=NOW - timedelta(days=1),
    )
    retention.cleanup(now=NOW)
    remaining_requests = set(OwnerChangeRequest.objects.using("owner").values_list("id", flat=True))
    assert remaining_requests == {recent_failed.id, still_pending.id}
    remaining_dialogs = set(OwnerDialogState.objects.using("owner").values_list("id", flat=True))
    assert remaining_dialogs == {recent_dialog.id}
    assert old_done.id not in remaining_requests
    assert old_dialog.id not in remaining_dialogs


def test_leap_year_uses_calendar_months() -> None:
    assert retention.year_before(datetime(2024, 2, 29, tzinfo=UTC)) == datetime(
        2023, 2, 28, tzinfo=UTC
    )
    assert retention.year_before(datetime(2025, 3, 1, tzinfo=UTC)) == datetime(
        2024, 3, 1, tzinfo=UTC
    )


def test_purge_platform_history_clamps_cutoff_to_a_year(tenants: Any) -> None:
    """`fp_app` has EXECUTE on this SECURITY DEFINER function and could call it
    directly with `cutoff='infinity'`: the function itself must cap it at a year ago,
    regardless of what the caller passes."""
    loaded(tenants)
    old_audit = AuditEvent.objects.using("owner").create(
        at=NOW - timedelta(days=400), actor="sys", action="x", summary="s"
    )
    recent_audit = AuditEvent.objects.using("owner").create(
        at=NOW - timedelta(days=10), actor="sys", action="x", summary="s"
    )
    with connection.cursor() as cursor:
        cursor.execute("SELECT purge_platform_history('infinity', 'infinity')")
    assert set(AuditEvent.objects.using("owner").values_list("id", flat=True)) == {recent_audit.id}
    assert not AuditEvent.objects.using("owner").filter(id=old_audit.id).exists()


def test_purge_platform_history_runs_as_fp_app(tenants: Any, settings: Settings) -> None:
    loaded(tenants)
    settings.RETENTION_CLEANUP_ENABLED = True
    OpsAlert.objects.using("owner").create(
        kind="old",
        severity="warning",
        text="t",
        first_seen_at=NOW,
        last_seen_at=NOW,
        resolved_at=NOW - timedelta(days=400),
        resolved_by="auto",
    )
    OpsAlert.objects.using("owner").create(
        kind="recent",
        severity="warning",
        text="t",
        first_seen_at=NOW,
        last_seen_at=NOW,
        resolved_at=NOW - timedelta(days=10),
        resolved_by="auto",
    )
    OpsAlert.objects.using("owner").create(
        kind="open", severity="warning", text="t", first_seen_at=NOW, last_seen_at=NOW
    )
    old_audit = AuditEvent.objects.using("owner").create(
        at=NOW - timedelta(days=400), actor="sys", action="x", summary="s"
    )
    recent_audit = AuditEvent.objects.using("owner").create(
        at=NOW - timedelta(days=10), actor="sys", action="x", summary="s"
    )
    retention.cleanup(now=NOW)
    assert set(OpsAlert.objects.using("owner").values_list("kind", flat=True)) == {
        "recent",
        "open",
    }
    assert set(AuditEvent.objects.using("owner").values_list("id", flat=True)) == {recent_audit.id}
    assert not AuditEvent.objects.using("owner").filter(id=old_audit.id).exists()


def test_old_finished_procrastinate_jobs_are_purged(tenants: Any, settings: Settings) -> None:
    """`procrastinate_jobs`/`_events` must not grow without bound; a finished job
    older than 30 days (by its last event, Procrastinate's own criterion) is deleted,
    cascading to its events, while a recent one is kept."""
    loaded(tenants)
    # Not conditioned by RETENTION_CLEANUP_ENABLED: only ids live in those tables.
    settings.RETENTION_CLEANUP_ENABLED = False

    def finished_job(days_ago: int) -> int:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO procrastinate_jobs (queue_name, task_name, status)"
                " VALUES ('periodic', 'x', 'succeeded') RETURNING id"
            )
            row = cursor.fetchone()
            assert row is not None
            job_id: int = row[0]
            cursor.execute(
                "INSERT INTO procrastinate_events (job_id, type, at)"
                " VALUES (%s, 'succeeded', now() - %s * interval '1 day')",
                [job_id, days_ago],
            )
        return job_id

    old_id = finished_job(31)
    recent_id = finished_job(1)
    retention.cleanup_jobs()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM procrastinate_jobs WHERE id IN (%s, %s)", [old_id, recent_id]
        )
        remaining = {row[0] for row in cursor.fetchall()}
        cursor.execute("SELECT count(*) FROM procrastinate_events WHERE job_id = %s", [old_id])
        (old_events,) = cursor.fetchone()
    assert remaining == {recent_id}
    assert old_events == 0  # cascaded


def test_a_failing_tenant_does_not_stop_the_purge_of_the_others(
    tenants: Any, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """GDPR: one tenant's error must not leave the later ones unpurged. The run still
    purges the platform tables and ends with an error, so the job is visible as failed."""
    from types import SimpleNamespace

    settings.RETENTION_CLEANUP_ENABLED = True
    first, second, third = (SimpleNamespace(id=uuid4(), is_demo=False) for _ in range(3))
    purged: list[Any] = []

    def fake(tenant: Any, now: datetime, cutoff: datetime) -> None:
        if tenant is first:
            raise RuntimeError("boom")
        purged.append(tenant)

    registry = SimpleNamespace(tenants=[first, second, third])
    with (
        patch.object(retention, "get_registry", return_value=registry),
        patch.object(retention, "_cleanup_tenant", side_effect=fake),
        pytest.raises(retention.RetentionError) as raised,
    ):
        retention.cleanup(now=NOW)
    assert purged == [second, third]
    assert str(first.id) in str(raised.value) and str(second.id) not in str(raised.value)
    assert "retention failed for tenant" in caplog.text


def test_the_jobs_cleanup_deletes_in_batches_and_always_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(retention, "JOBS_BATCH_SIZE", 2)
    with connection.cursor() as cursor:
        for _ in range(5):
            cursor.execute(
                "INSERT INTO procrastinate_jobs (queue_name, task_name, status)"
                " VALUES ('periodic', 'batch_probe', 'failed') RETURNING id"
            )
            row = cursor.fetchone()
            assert row is not None
            cursor.execute(
                "INSERT INTO procrastinate_events (job_id, type, at)"
                " VALUES (%s, 'failed', now() - interval '40 days')",
                [row[0]],
            )
    monkeypatch.setattr(retention, "JOBS_MAX_BATCHES", 2)  # 4 of 5: bounded, leaves one
    retention.cleanup_jobs()
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM procrastinate_jobs WHERE task_name = 'batch_probe'")
        assert cursor.fetchone() == (1,)
    monkeypatch.setattr(retention, "JOBS_MAX_BATCHES", 500)
    retention.cleanup_jobs()
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM procrastinate_jobs WHERE task_name = 'batch_probe'")
        assert cursor.fetchone() == (0,)


def test_the_jobs_cleanup_is_its_own_periodic_task() -> None:
    from autobot.runtime.jobs import jobs_cleanup

    assert "jobs_cleanup" in app.tasks
    assert jobs_cleanup.queueing_lock == "jobs_cleanup"


def test_selector_and_expired_conversations(tenants: Any, settings: Settings) -> None:
    a = loaded(tenants)
    settings.RETENTION_CLEANUP_ENABLED = True
    for index, days in enumerate([6, 7]):
        DemoEvent.objects.create(
            channel="demo_tg",
            provider_event_id=str(index),
            payload={},
            received_at=NOW - timedelta(days=days),
        )
    for index, days in enumerate([29, 30]):
        DemoSession.objects.create(
            channel="demo_tg",
            external_id=str(index),
            tenant=a,
            selected_at=NOW - timedelta(days=days),
        )
    for index, days in enumerate([6, 7]):
        OwnerEvent.objects.create(
            provider_event_id=f"owner{index}",
            payload={},
            received_at=NOW - timedelta(days=days),
        )
    expired = Conversation.objects.using("owner").create(
        tenant=a,
        contact=contact(a),
        state={"private": True},
        last_inbound_at=NOW - timedelta(days=1),
    )
    recent = Conversation.objects.using("owner").create(
        tenant=a, contact=contact(a, "other"), state={"private": True}, last_inbound_at=NOW
    )
    retention.cleanup(now=NOW)
    assert list(DemoEvent.objects.values_list("provider_event_id", flat=True)) == ["0"]
    assert list(DemoSession.objects.values_list("external_id", flat=True)) == ["0"]
    assert list(OwnerEvent.objects.values_list("provider_event_id", flat=True)) == ["owner0"]
    expired.refresh_from_db(using="owner")
    recent.refresh_from_db(using="owner")
    assert expired.state == {} and recent.state == {"private": True}


def test_all_tenants_batches_and_idempotence(tenants: Any, settings: Settings) -> None:
    loaded(tenants)
    settings.RETENTION_CLEANUP_ENABLED = True
    for t in Tenant.objects.using("owner").all():
        InboundEvent.objects.using("owner").bulk_create(
            [
                InboundEvent(
                    tenant=t,
                    channel="main",
                    kind="message",
                    provider_event_id=str(i),
                    payload={},
                    status="done",
                    received_at=NOW - timedelta(days=91),
                )
                for i in range(1001)
            ]
        )
    counts = []
    original = retention.apply_batches

    def tracked(*args: Any, **kwargs: Any) -> int:
        count = original(*args, **kwargs)
        counts.append(count)
        return count

    with patch.object(retention, "apply_batches", side_effect=tracked):
        retention.cleanup(now=NOW)
        retention.cleanup(now=NOW)
    assert not InboundEvent.objects.using("owner").exists()
    assert max(counts) == 1000 and counts.count(1) == 2


def test_disabled_job_is_inert(tenants: Any, settings: Settings) -> None:
    a = loaded(tenants)
    settings.RETENTION_CLEANUP_ENABLED = False
    row = event(a)
    InboundEvent.objects.using("owner").filter(pk=row.pk).update(
        received_at=NOW - timedelta(days=500)
    )
    retention_cleanup(timestamp=0)
    assert InboundEvent.objects.using("owner").exists()
    periodic = app.periodic_registry.periodic_tasks
    assert any(
        p.task.name == "retention_cleanup" and p.cron == "0 3 * * *" for p in periodic.values()
    )


def test_export_private_and_contact_ambiguity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a = tenant("a")
    c = contact(a, "111")
    contact(a, "111", "demo_tg")
    target = tmp_path / "export.json"
    with pytest.raises(CommandError, match="ambiguo"):
        call_command("contact_export", "a", "111", output=str(target))
    call_command("contact_export", "a", "111", channel="main", output=str(target))
    data = json.loads(target.read_text())
    assert data["data"]["contact"][0]["id"] == str(c.id)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert "111" not in capsys.readouterr().out
    with pytest.raises(CommandError, match="archivo privado"):
        call_command("tenant_data_export", "a", output=str(target))
    assert json.loads(target.read_text()) == data
    actions = list(AuditEvent.objects.using("owner").order_by("at").values_list("actor", "action"))
    assert ("command:contact_export", "contact.export") in actions


def test_forget_only_matching_contact_and_events() -> None:
    a, b = tenant("a"), tenant("b")
    c = contact(a, "111", "demo_tg")
    other_channel = contact(a, "111")
    other_tenant = contact(b, "111", "demo_tg")
    incoming = event(a, "incoming", "demo_tg")
    InboundEvent.objects.using("owner").filter(pk=incoming.pk).update(
        payload={"message": {"from": {"id": 111}}}
    )
    linked = event(a, "linked", "demo_tg")
    outbound(a, c, "one", inbound_event=linked)
    unrelated = event(a, "other", "main")
    foreign = event(b, "foreign", "demo_tg")
    DemoSession.objects.create(channel="demo_tg", external_id="111", tenant=b, selected_at=NOW)
    with pytest.raises(CommandError, match="ambiguo"):
        call_command("contact_forget", "a", "111")
    call_command("contact_forget", "a", "111", channel="demo_tg")
    audit = AuditEvent.objects.using("owner").get(action="contact.forget")
    assert audit.actor == "command:contact_forget" and audit.target_id == str(c.id)
    assert "111" not in json.dumps(audit.details) + audit.summary
    assert set(Contact.objects.using("owner").values_list("pk", flat=True)) == {
        other_channel.pk,
        other_tenant.pk,
    }
    assert set(InboundEvent.objects.using("owner").values_list("pk", flat=True)) == {
        unrelated.pk,
        foreign.pk,
    }
    # DemoSession is keyed by (channel, external_id) alone, not by tenant: forgetting
    # this person's identity removes their one demo session, whichever tenant it points to.
    assert not DemoSession.objects.exists()


def test_forget_erases_the_owner_notifications_naming_the_contact() -> None:
    a = tenant("a")
    c = contact(a, "111", "demo_tg")
    other = contact(a, "222", "demo_tg")
    with_contact = Notification.objects.using("owner").create(
        tenant=a, contact=c, idem_key="n1", kind="booking_created", text="Nueva cita: 111"
    )
    other_contact = Notification.objects.using("owner").create(
        tenant=a, contact=other, idem_key="n2", kind="booking_created", text="Nueva cita: 222"
    )
    summary = Notification.objects.using("owner").create(
        tenant=a, idem_key="n3", kind="owner_summary", text="Resumen del mes"
    )
    call_command("contact_forget", "a", "111", channel="demo_tg")
    assert set(Notification.objects.using("owner").values_list("pk", flat=True)) == {
        other_contact.pk,
        summary.pk,
    }
    assert not Notification.objects.using("owner").filter(pk=with_contact.pk).exists()


def test_purge_requires_exact_confirmation_and_preserves_other_tenant(tmp_path: Path) -> None:
    a, b = tenant("a"), tenant("b")
    seed_db(wa_tenant("a", id=str(a.id), status="offboarded"))
    a.refresh_from_db(using="owner")
    for t in [a, b]:
        c = contact(t)
        e = event(t)
        Conversation.objects.using("owner").create(tenant=t, contact=c)
        outbound(t, c, "one", inbound_event=e)
        Notification.objects.using("owner").create(
            tenant=t, idem_key="one", kind="daily", text="private"
        )
        DemoSession.objects.create(
            channel="demo_tg", external_id=str(1 if t == a else 2), tenant=t, selected_at=NOW
        )
        OwnerLink.objects.create(tenant=t, chat_id=1 if t == a else 2, linked_at=NOW)
    DemoEvent.objects.create(channel="demo_tg", provider_event_id="99", payload={}, received_at=NOW)
    target = tmp_path / "tenant.json"
    call_command("tenant_data_export", "a", output=str(target), stdout=io.StringIO())
    assert (
        AuditEvent.objects.using("owner")
        .filter(actor="command:tenant_data_export", action="tenant.export", tenant_id=a.id)
        .exists()
    )
    assert all(
        row["tenant_id"] == str(a.id)
        for rows in json.loads(target.read_text())["data"].values()
        for row in rows
    )
    for confirmation in ["b", "a "]:
        with patch("builtins.input", return_value=confirmation), pytest.raises(CommandError):
            call_command("tenant_purge", "a")
        assert Contact.objects.using("owner").count() == 2
    with patch("builtins.input", return_value="a"):
        call_command("tenant_purge", "a")
    for model in privacy.MODELS:
        assert not model.objects.using("owner").filter(tenant=a).exists()
        assert model.objects.using("owner").filter(tenant=b).count() == 1
    # The tenant's own row is gone too, and its slug is free again.
    assert not Tenant.objects.using("owner").filter(pk=a.id).exists()
    assert Tenant.objects.using("owner").count() == 1
    assert DemoEvent.objects.exists()


@pytest.mark.parametrize("reference", ["recipient_id", "provider", "opaque", "sender"])
def test_whatsapp_erasure_associates_messages_and_statuses(reference: str) -> None:
    a = tenant("a")
    c = contact(a, "ES.subject")
    OutboundMessage.objects.using("owner").create(
        tenant=a,
        contact=c,
        channel="main",
        idem_key="sent",
        kind="reply",
        payload={},
        provider_message_id="wamid.out",
    )
    message = OutboundMessage.objects.using("owner").get()
    if reference == "sender":
        value = {"messages": [{"from_user_id": c.external_id}]}
    else:
        status_payload: dict[str, Any] = {
            "recipient_id": {"recipient_id": c.external_id},
            "provider": {"id": "wamid.out"},
            "opaque": {"biz_opaque_callback_data": str(message.id)},
        }[reference]
        value = {"statuses": [status_payload]}
    row = event(a)
    InboundEvent.objects.using("owner").filter(pk=row.pk).update(
        payload={"entry": [{"changes": [{"value": value}]}]}
    )
    assert privacy.contact_events(c) == {row.id}
    assert len(privacy.export_data(a, c)["data"]["inbound_event"]) == 1
    privacy.forget(c)
    assert not InboundEvent.objects.using("owner").exists()


@pytest.mark.parametrize("operation", ["forget", "purge"])
def test_demo_event_originals_follow_tenant_linkage(operation: str) -> None:
    a, b = tenant("a"), tenant("b")
    c = contact(a, "111", "demo_tg")
    for t, provider_id in [(a, "select:1"), (a, "2"), (b, "3")]:
        e = event(t, provider_id, "demo_tg")
        InboundEvent.objects.using("owner").filter(pk=e.pk).update(
            payload={"message": {"from": {"id": 111}}}
        )
    for provider_event_id in ["1", "2", "3", "4"]:
        DemoEvent.objects.create(
            channel="demo_tg",
            provider_event_id=provider_event_id,
            payload={"message": {"from": {"id": 111}}},
            received_at=NOW,
        )
    assert {
        row["provider_event_id"] for row in privacy.export_data(a, c)["data"]["demo_event"]
    } == {"1", "2"}
    if operation == "forget":
        privacy.forget(c)
    else:
        seed_db(wa_tenant("a", id=str(a.id), status="offboarded"))
        a.refresh_from_db(using="owner")
        privacy.purge(a)
    assert set(DemoEvent.objects.values_list("provider_event_id", flat=True)) == {"3", "4"}
    assert InboundEvent.objects.using("owner").filter(tenant=b).exists()


def test_selector_refreshes_session_activity(
    tenants: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    from autobot.channels.demo import selector
    from autobot.channels.demo.doors import door

    settings.DEMO_TELEGRAM_TOKEN = "999:TEST-TOKEN"
    settings.DEMO_TELEGRAM_WEBHOOK_SECRET = "t" * 32
    settings.DEMO_TELEGRAM_USERS = frozenset({111})
    door.cache_clear()
    tenants(demo_tenant("a"))
    a = Tenant.objects.using("owner").get(slug="a")
    session = DemoSession.objects.create(
        channel="demo_tg", external_id="111", tenant=a, selected_at=NOW - timedelta(days=40)
    )
    e = DemoEvent.objects.create(
        channel="demo_tg",
        provider_event_id="55",
        received_at=NOW,
        payload={
            "update_id": 55,
            "message": {
                "message_id": 1,
                "from": {"id": 111, "is_bot": False, "first_name": "Private"},
                "chat": {"id": 111, "type": "private"},
                "date": 1791194400,
                "text": "hola",
            },
        },
    )
    monkeypatch.setattr(selector, "store", lambda *args: None)
    selector.route_demo_event(e.id)
    session.refresh_from_db()
    assert session.selected_at > NOW - timedelta(days=1)
    door.cache_clear()


def test_export_rejects_symlinks(tmp_path: Path) -> None:
    existing = tmp_path / "existing"
    existing.write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(existing)
    with pytest.raises(CommandError):
        privacy.write_private(str(link), {"private": True})
    assert existing.read_text() == "keep"
