# ruff: noqa: F811
"""Ambiguous sends are reconciled (ADR-026): resent once after the wait when a duplicate is
harmless, never twice, never expired, never on evidence of delivery."""

import json
from datetime import timedelta
from typing import Any

import httpx
import pytest
from django.utils import timezone

from autobot.channels import adapters
from autobot.channels.base import StatusItem
from autobot.runtime import outbound, process, reconcile
from autobot.runtime.models import Contact, InboundEvent, Notification, OutboundMessage
from autobot.runtime.outbound import RECONCILE_WAIT, dup_policy
from autobot.tenancy.tx import tenant_tx
from tests.helpers.integration import (
    events,
    fixture,
    jobs,
    post_tg,
    post_wa,
    tg_tenant,
    wa_tenant,
    wa_text,
)
from tests.platform.runtime.test_outbound_expiry import (  # noqa: F401
    Clock,
    Meta,
    apologies,
    clock,
    meta,
    reload,
    reply_to,
    tenant,
    try_send,
)

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]


def make_unknown(message: OutboundMessage, clock: Clock, **fields: Any) -> OutboundMessage:
    OutboundMessage.objects.using("owner").filter(id=message.id).update(
        status="unknown", unknown_at=clock.now, last_error="timeout", **fields
    )
    return reload(message)


def run() -> reconcile.ReconcileResult:
    return reconcile.reconcile_tenant(tenant(), timezone.now())


def test_resent_once_after_the_wait_not_before(tenants: Any, clock: Clock, meta: Meta) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    jobs_before = len(jobs())
    clock.advance(minutes=9)
    assert run().resent == 0 and reload(message).status == "unknown"

    clock.advance(minutes=2)
    assert run().resent == 1
    resent = reload(message)
    assert resent.status == "pending" and resent.ambiguous_resends == 1
    assert resent.unknown_at is None
    assert len(jobs()) == jobs_before + 1
    name, lock, args, queue = jobs()[-1]
    assert (
        (name, queue) == ("send_message", "outbound")
        and lock is not None
        and lock.startswith("out:")
    )
    assert args == {"tenant_id": str(message.tenant_id), "outbound_id": str(message.id)}

    try_send(message)
    assert reload(message).status == "sent" and len(meta.sent_texts()) == 1


def test_never_twice(tenants: Any, clock: Clock, meta: Meta, monkeypatch: Any) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    clock.advance(minutes=11)
    assert run().resent == 1
    # The resend is ambiguous again (a 500 with no body): it stays unknown for a person.
    monkeypatch.setattr(
        adapters.WHATSAPP,
        "client",
        httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))),
    )
    try_send(message)
    again = reload(message)
    assert again.status == "unknown" and again.ambiguous_resends == 1
    clock.advance(hours=1)
    assert run().resent == 0
    assert reload(message).status == "unknown"


def test_a_status_webhook_is_evidence(tenants: Any, clock: Clock, meta: Meta) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    with tenant_tx(tenant().id):
        process._update_from_status(
            OutboundMessage.objects.get(id=message.id),
            StatusItem(
                provider_event_id="e1",
                outbound_ref=None,
                provider_message_id="wamid.1",
                status="delivered",
                pricing_category=None,
                billable=None,
                error=None,
                payload={},
            ),
        )
    clock.advance(minutes=11)
    assert run().resent == 0
    assert reload(message).status == "sent" and not meta.requests


def test_a_discarded_message_is_left_alone(tenants: Any, clock: Clock, meta: Meta) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    OutboundMessage.objects.using("owner").filter(id=message.id).update(status="discarded")
    clock.advance(minutes=11)
    result = run()
    assert (result.resent, result.expired) == (0, 0)
    assert reload(message).status == "discarded" and not meta.requests


def test_a_provider_id_is_evidence(tenants: Any, clock: Clock, meta: Meta) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock, provider_message_id="wamid.9")
    clock.advance(minutes=11)
    assert run().resent == 0 and reload(message).status == "unknown"


def test_an_expired_message_is_marked_expired_not_resent(
    tenants: Any, clock: Clock, meta: Meta
) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    clock.advance(minutes=31)  # past the reply's 30 minutes
    result = run()
    assert (result.resent, result.expired) == (0, 1)
    assert reload(message).status == "expired" and not meta.requests


def test_an_unsafe_class_stays_for_a_person(
    tenants: Any, clock: Clock, meta: Meta, monkeypatch: Any
) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    monkeypatch.setattr(reconcile, "SAFE_DUP_KINDS", ())
    clock.advance(minutes=11)
    assert run().resent == 0 and reload(message).status == "unknown"
    assert dup_policy("reply") == dup_policy("proactive") == "safe"
    assert dup_policy("payment") == "unsafe"


def test_a_person_resend_is_not_doubled(tenants: Any, clock: Clock, meta: Meta) -> None:
    from autobot.ops import actions

    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    clock.advance(minutes=11)
    assert actions.resend(message.id, actor="op").ok
    assert reload(message).ambiguous_resends == 1
    OutboundMessage.objects.using("owner").filter(id=message.id).update(
        status="unknown", unknown_at=clock.now
    )
    clock.advance(minutes=11)
    assert run().resent == 0


def test_the_periodic_task_is_registered() -> None:
    from autobot.runtime.jobs import RECONCILE_UNKNOWN, app

    assert RECONCILE_UNKNOWN in app.tasks
    assert timedelta(minutes=10) == RECONCILE_WAIT
    assert outbound.MAX_AMBIGUOUS_RESENDS == 1


def test_held_notices_expire(tenants: Any, clock: Clock) -> None:
    tenants(wa_tenant())
    with tenant_tx(tenant().id):
        row = Notification.objects.create(
            tenant_id=tenant().id, idem_key="n", kind="booking", text="x", status="held"
        )
    assert reconcile.expire_held(tenant().id, clock.now) == 0
    clock.advance(hours=3)
    assert reconcile.expire_held(tenant().id, clock.now) == 1
    assert Notification.objects.using("owner").get(id=row.id).status == "expired"


# ── A reply the contact has already moved past is not resent ───────────────────────


def tg_text(update_id: int) -> bytes:
    body = json.loads(fixture("telegram/message.json"))
    body["update_id"] = update_id
    body["message"]["message_id"] = update_id
    return json.dumps(body).encode()


class Chat:
    """One contact talking through a channel: each `say` is one incoming message, processed,
    and returns the reply rows it created."""

    def __init__(self, tenants: Any, clock: Clock, kind: str) -> None:
        self.clock, self.kind, self.n = clock, kind, 810000100
        tenants(wa_tenant() if kind == "wa" else tg_tenant())
        self.slug = kind if kind == "wa" else "tg"

    @property
    def tenant(self) -> Any:
        from autobot.tenancy.registry import get_registry

        return get_registry().by_slug[self.slug]

    def say(self, text: str = "hola") -> list[OutboundMessage]:
        known = set(OutboundMessage.objects.using("owner").values_list("id", flat=True))
        self.n += 1
        body = wa_text(text) if self.kind == "wa" else tg_text(self.n)
        assert (post_wa if self.kind == "wa" else post_tg)(body) == 200
        process.process_event(self.tenant.id, events()[-1].id, last_attempt=False)
        return list(
            OutboundMessage.objects.using("owner")
            .exclude(id__in=known)
            .order_by("seq", "created_at")
        )

    def run(self) -> reconcile.ReconcileResult:
        return reconcile.reconcile_tenant(self.tenant, timezone.now())

    def proactive(self, like: OutboundMessage, key: str) -> OutboundMessage:
        with tenant_tx(self.tenant.id):
            return OutboundMessage.objects.create(
                tenant_id=self.tenant.id,
                contact_id=like.contact_id,
                channel=like.channel,
                idem_key=key,
                kind="proactive",
                payload=like.payload,
            )

    def mark(self, message: OutboundMessage, status: str, **fields: Any) -> None:
        OutboundMessage.objects.using("owner").filter(id=message.id).update(status=status, **fields)


@pytest.fixture(params=["wa", "tg"])
def chat(request: Any, tenants: Any, clock: Clock, meta: Meta) -> Chat:
    return Chat(tenants, clock, request.param)


def doubtful_then_later(chat: Chat, later: str = "sent") -> tuple[OutboundMessage, OutboundMessage]:
    doubtful = chat.say("uno")[0]
    chat.mark(doubtful, "unknown", unknown_at=chat.clock.now, last_error="timeout")
    chat.clock.advance(minutes=2)
    newer = chat.say("dos")[0]
    chat.mark(newer, later)
    chat.clock.advance(minutes=9)
    return reload(doubtful), reload(newer)


def test_a_doubtful_reply_is_closed_when_a_later_reply_went_out(chat: Chat) -> None:
    doubtful, _ = doubtful_then_later(chat)
    jobs_before = len(jobs())
    result = chat.run()
    assert (result.resent, result.expired, result.superseded) == (0, 0, 1)
    closed = reload(doubtful)
    assert closed.status == "expired" and closed.unknown_at is None
    assert closed.last_error == "superseded by a later reply" and closed.ambiguous_resends == 0
    assert len(jobs()) == jobs_before  # nothing queued
    assert not apologies()  # closed with no apology, and so no incident (not failed/unknown)


@pytest.mark.parametrize("later", ["pending", "unknown", "failed", "expired"])
def test_a_later_reply_that_did_not_go_out_changes_nothing(chat: Chat, later: str) -> None:
    doubtful, _ = doubtful_then_later(chat, later)
    result = chat.run()
    assert (result.resent, result.superseded) == (1, 0)
    assert reload(doubtful).status == "pending"


def test_a_sent_reply_to_an_earlier_event_does_not_count(chat: Chat) -> None:
    # The incoming message of the "later" reply is older than the doubtful one's.
    doubtful, newer = doubtful_then_later(chat)
    assert doubtful.inbound_event_id and newer.inbound_event_id
    older = InboundEvent.objects.using("owner").get(id=doubtful.inbound_event_id)
    InboundEvent.objects.using("owner").filter(id=newer.inbound_event_id).update(
        received_at=older.received_at - timedelta(minutes=1)
    )
    assert chat.run().resent == 1


def test_another_bubble_of_the_same_reply_is_not_a_later_reply(chat: Chat) -> None:
    doubtful = chat.say("uno")[0]
    chat.mark(doubtful, "unknown", unknown_at=chat.clock.now, last_error="timeout")
    chat.clock.advance(minutes=1)
    with tenant_tx(chat.tenant.id):
        OutboundMessage.objects.create(
            tenant_id=chat.tenant.id,
            contact=Contact.objects.get(id=doubtful.contact_id),
            channel=doubtful.channel,
            idem_key=f"reply:{doubtful.inbound_event_id}:7",
            seq=7,
            kind="reply",
            payload=doubtful.payload,
            inbound_event_id=doubtful.inbound_event_id,
            status="sent",
        )
    chat.clock.advance(minutes=10)
    result = chat.run()
    assert (result.resent, result.superseded) == (1, 0)


def test_an_apology_is_not_a_later_reply(chat: Chat) -> None:
    doubtful = chat.say("uno")[0]
    chat.mark(doubtful, "unknown", unknown_at=chat.clock.now, last_error="timeout")
    chat.clock.advance(minutes=2)
    newer = chat.say("dos")[0]
    # What a stale reply leaves behind: an apology for the newer event, already sent.
    chat.mark(newer, "expired")
    with tenant_tx(chat.tenant.id):
        OutboundMessage.objects.create(
            tenant_id=chat.tenant.id,
            contact=Contact.objects.get(id=newer.contact_id),
            channel=newer.channel,
            idem_key=f"apology:{newer.id}",
            kind="reply",
            payload=newer.payload,
            inbound_event_id=newer.inbound_event_id,
            status="sent",
        )
    chat.clock.advance(minutes=9)
    result = chat.run()
    assert (result.resent, result.superseded) == (1, 0)


def test_a_sent_reminder_is_not_a_later_reply(chat: Chat) -> None:
    doubtful = chat.say("uno")[0]
    chat.mark(doubtful, "unknown", unknown_at=chat.clock.now, last_error="timeout")
    chat.clock.advance(minutes=2)
    reminder = chat.proactive(doubtful, "r1")
    chat.mark(reminder, "sent")
    chat.clock.advance(minutes=9)
    assert (chat.run().resent, chat.run().superseded) == (1, 0)


def test_a_later_reply_of_another_contact_does_not_count(chat: Chat) -> None:
    doubtful, newer = doubtful_then_later(chat)
    with tenant_tx(chat.tenant.id):
        stranger = Contact.objects.create(
            tenant_id=chat.tenant.id, channel=doubtful.channel, external_id="otra-persona"
        )
    OutboundMessage.objects.using("owner").filter(id=newer.id).update(contact_id=stranger.id)
    assert chat.run().resent == 1


def test_a_reminder_that_is_doubtful_is_resent_whatever_came_later(chat: Chat) -> None:
    first = chat.say("uno")[0]
    chat.mark(first, "sent")
    reminder = chat.proactive(first, "r2")
    chat.mark(reminder, "unknown", unknown_at=chat.clock.now, last_error="timeout")
    chat.clock.advance(minutes=2)
    chat.mark(chat.say("dos")[0], "sent")
    chat.clock.advance(minutes=9)
    result = chat.run()
    assert (result.resent, result.superseded) == (1, 0)


def test_a_late_delivery_status_still_settles_a_superseded_reply(
    tenants: Any, clock: Clock, meta: Meta
) -> None:
    chat = Chat(tenants, clock, "wa")
    doubtful, _ = doubtful_then_later(chat)
    assert chat.run().superseded == 1
    with tenant_tx(chat.tenant.id):
        process._update_from_status(
            OutboundMessage.objects.get(id=doubtful.id),
            StatusItem("e9", None, "wamid.9", "delivered", None, None, None, {}),
        )
    again = reload(doubtful)
    assert (again.status, again.last_error) == ("sent", "") and again.provider_message_id


def test_the_later_reply_lookup_is_indexed(chat: Chat) -> None:
    from django.db import connection

    doubtful, _ = doubtful_then_later(chat)
    with tenant_tx(chat.tenant.id), connection.cursor() as cursor:
        cursor.execute("SET LOCAL enable_seqscan = off")
        query = OutboundMessage.objects.filter(
            tenant_id=chat.tenant.id,
            created_at__gt=doubtful.created_at,
            contact_id=doubtful.contact_id,
            channel=doubtful.channel,
            kind="reply",
            status="sent",
        ).query
        sql, params = query.sql_with_params()
        cursor.execute("EXPLAIN " + sql, params)
        plan = "\n".join(row[0] for row in cursor.fetchall())
    # A tiny table: the planner picks any index led by the tenant; what matters is that it
    # never reads the table whole (`created_at` is the range that `outbound_retention_idx` serves).
    assert "Index" in plan and "Seq Scan" not in plan, plan


# ── A stored, unapplied delivery status settles the doubt (apply_status) ───────────


def store_status(ref: str | None, wamid: str, name: str = "delivered") -> InboundEvent:
    body = json.loads(fixture("whatsapp/status_delivered.json"))
    status = body["entry"][0]["changes"][0]["value"]["statuses"][0]
    status.update(id=wamid, status=name)
    status.pop("biz_opaque_callback_data", None)
    if ref is not None:
        status["biz_opaque_callback_data"] = ref
    assert post_wa(json.dumps(body).encode()) == 200
    stored = events()[-1]
    assert (stored.kind, stored.status) == ("status", "pending")
    return stored


def test_a_stored_status_keeps_the_row_for_apply_status(
    tenants: Any, clock: Clock, meta: Meta
) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    stored = store_status(str(message.id), "wamid.77")
    clock.advance(minutes=11)
    jobs_before = len(jobs())
    result = run()
    assert (result.resent, result.superseded, result.awaiting_status) == (0, 0, 1)
    assert reload(message).status == "unknown" and reload(message).ambiguous_resends == 0
    assert len(jobs()) == jobs_before and not meta.requests

    clock.advance(minutes=5)  # still stuck: nothing changes pass after pass
    assert run().awaiting_status == 1 and reload(message).status == "unknown"

    process.apply_status(tenant().id, stored.id)  # the queue catches up
    assert (reload(message).status, reload(message).provider_message_id) == ("sent", "wamid.77")
    assert run() == reconcile.ReconcileResult() and not meta.requests


def test_a_stored_status_of_another_message_does_not_hold_it_back(
    tenants: Any, clock: Clock, meta: Meta
) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    store_status("00000000-0000-4000-8000-000000000000", "wamid.1")
    store_status(None, "wamid.2")  # no echoed id at all
    clock.advance(minutes=11)
    result = run()
    assert (result.resent, result.awaiting_status) == (1, 0)
    assert reload(message).status == "pending"


def test_only_pending_status_events_hold_it_back(tenants: Any, clock: Clock, meta: Meta) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    stored = store_status(str(message.id), "wamid.3")
    InboundEvent.objects.using("owner").filter(id=stored.id).update(status="done")  # not applied
    clock.advance(minutes=11)
    result = run()
    assert (result.resent, result.awaiting_status) == (1, 0)


def test_only_status_events_hold_it_back(tenants: Any, clock: Clock, meta: Meta) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    stored = store_status(str(message.id), "wamid.8")
    InboundEvent.objects.using("owner").filter(id=stored.id).update(kind="message")
    clock.advance(minutes=11)
    assert (run().resent, run().awaiting_status) == (1, 0)


def test_a_backlog_of_other_statuses_does_not_hide_it(
    tenants: Any, clock: Clock, meta: Meta, monkeypatch: Any
) -> None:
    tenants(wa_tenant())
    monkeypatch.setattr(reconcile, "STATUS_BATCH", 3)
    message = make_unknown(reply_to(), clock)
    for n in range(8):  # more unrelated pending statuses than a batch, all older
        store_status("00000000-0000-4000-8000-00000000000" + str(n), f"wamid.o{n}")
        clock.advance(seconds=1)
    store_status(str(message.id), "wamid.mine")
    clock.advance(minutes=11)
    result = run()
    assert (result.resent, result.awaiting_status) == (0, 1)
    assert reload(message).status == "unknown"


def test_the_window_ignores_rows_that_just_expired(tenants: Any, clock: Clock, meta: Meta) -> None:
    tenants(wa_tenant())
    old = make_unknown(reply_to(), clock)
    clock.advance(minutes=25)
    young = make_unknown(reply_to("otra"), clock)
    store_status("00000000-0000-4000-8000-000000000001", "wamid.x")
    clock.advance(minutes=11)  # `old` is past its 30 minutes; `young` is not
    result = run()
    assert (result.expired, result.resent) == (1, 1)
    assert reload(old).status == "expired" and reload(young).status == "pending"


def test_a_stuck_status_does_not_hold_it_past_its_expiry(
    tenants: Any, clock: Clock, meta: Meta
) -> None:
    tenants(wa_tenant())
    message = make_unknown(reply_to(), clock)
    stored = store_status(str(message.id), "wamid.4")
    clock.advance(minutes=11)
    assert run().awaiting_status == 1
    clock.advance(minutes=20)  # past the reply's 30 minutes: it lapses like any other
    result = run()
    assert (result.expired, result.awaiting_status) == (1, 0)
    assert reload(message).status == "expired" and not meta.requests
    process.apply_status(tenant().id, stored.id)  # and a late status still proves delivery
    assert reload(message).status == "sent"


def test_a_stored_status_beats_a_later_reply_check(tenants: Any, clock: Clock, meta: Meta) -> None:
    chat = Chat(tenants, clock, "wa")
    doubtful, _ = doubtful_then_later(chat)
    stored = store_status(str(doubtful.id), "wamid.5")
    assert (chat.run().superseded, chat.run().awaiting_status) == (0, 1)
    process.apply_status(chat.tenant.id, stored.id)
    assert reload(doubtful).status == "sent"


def test_without_unknown_rows_no_status_is_read(tenants: Any, clock: Clock, meta: Meta) -> None:
    from django.db import connections
    from django.test.utils import CaptureQueriesContext

    tenants(wa_tenant())
    store_status("00000000-0000-4000-8000-000000000000", "wamid.6")
    with CaptureQueriesContext(connections["default"]) as queries:
        assert run() == reconcile.ReconcileResult()
    assert not [q for q in queries if 'FROM "inbound_event"' in q["sql"]]
    assert len([q for q in queries if 'FROM "outbound_message"' in q["sql"]]) == 1


# ── What each condition of the later-reply rule keeps out ──────────────────────────


def test_a_doubtful_reply_with_no_incoming_event_is_resent(chat: Chat) -> None:
    doubtful, _ = doubtful_then_later(chat)
    OutboundMessage.objects.using("owner").filter(id=doubtful.id).update(inbound_event=None)
    assert (chat.run().resent, chat.run().superseded) == (1, 0)


def test_a_doubtful_apology_is_resent_even_with_a_later_reply(chat: Chat) -> None:
    doubtful, _ = doubtful_then_later(chat)
    OutboundMessage.objects.using("owner").filter(id=doubtful.id).update(
        idem_key=f"apology:{doubtful.id}"
    )
    result = chat.run()
    assert (result.resent, result.superseded) == (1, 0)


def test_a_later_reply_on_another_channel_does_not_count(chat: Chat) -> None:
    doubtful, newer = doubtful_then_later(chat)
    OutboundMessage.objects.using("owner").filter(id=newer.id).update(channel="demo_tg")
    assert chat.run().resent == 1


def test_a_later_proactive_with_an_event_does_not_count(chat: Chat) -> None:
    doubtful, newer = doubtful_then_later(chat)
    OutboundMessage.objects.using("owner").filter(id=newer.id).update(kind="proactive")
    assert chat.run().resent == 1


def test_one_query_serves_the_whole_batch(chat: Chat) -> None:
    from django.db import connections
    from django.test.utils import CaptureQueriesContext

    doubtful, _ = doubtful_then_later(chat)
    for n in range(3):
        extra = chat.say(f"x{n}")[0]
        chat.mark(extra, "unknown", unknown_at=doubtful.unknown_at, last_error="timeout")
    with CaptureQueriesContext(connections["default"]) as queries:
        chat.run()
    sent_lookups = [
        q for q in queries if 'FROM "outbound_message"' in q["sql"] and "'sent'" in q["sql"]
    ]
    assert len(sent_lookups) == 1


def test_a_doubtful_proactive_with_an_event_is_resent_even_with_a_later_reply(chat: Chat) -> None:
    doubtful, _ = doubtful_then_later(chat)
    OutboundMessage.objects.using("owner").filter(id=doubtful.id).update(kind="proactive")
    result = chat.run()
    assert (result.resent, result.superseded) == (1, 0)


def test_a_later_sent_reply_without_its_event_is_ignored(chat: Chat) -> None:
    doubtful, newer = doubtful_then_later(chat)
    assert doubtful.inbound_event_id and newer.inbound_event_id
    older = InboundEvent.objects.using("owner").get(id=doubtful.inbound_event_id)
    InboundEvent.objects.using("owner").filter(id=newer.inbound_event_id).update(
        received_at=older.received_at - timedelta(minutes=1)  # this one does not count
    )
    chat.clock.advance(seconds=1)
    purged = chat.say("tres")[0]  # a sent reply whose event was purged afterwards
    chat.mark(purged, "sent", inbound_event=None)
    result = chat.run()
    assert (result.resent, result.superseded) == (1, 0)
