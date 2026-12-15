"""`ContinueLater` (ADR-033) with a toy pack and the real database: the first run answers and
leaves the conversation busy, `continue_event` runs the same message again, and whatever
happens the contact ends with one answer and the conversation free."""

from datetime import timedelta
from typing import Any

import pytest
from django.db import connections
from django.utils import timezone

from autobot.runtime import continuation, sweeps
from autobot.runtime.models import InboundEvent, Notification, OutboundMessage
from autobot.tenancy.registry import reset_registry
from core.actions import ContinueLater, NotifyOwner
from core.conversation import CONTINUE_WAITS_S, RECOVERY_TEXT
from core.messages import IncomingMessage
from core.pack import Continuation, PackContext, PackResult
from core.replies import Text
from tests.fixtures.toy_pack import pack as toy
from tests.helpers.integration import jobs, wa_press, wa_tenant, wa_text
from tests.platform.runtime.test_process import (
    bodies,
    conversation,
    receive,
    tenant,
    use_pack,
)

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]

READY_AT = {"followup": 2}  # the run that finally gets an answer from the outside


def slow(ctx: PackContext, message: IncomingMessage) -> PackResult:
    if message.payload != "slow":
        return toy.handle(ctx, message)
    if ctx.followup == 0:
        return PackResult([Text("Lo estoy haciendo")], state={}, actions=[ContinueLater()])
    if ctx.followup < READY_AT["followup"]:
        return PackResult(actions=[ContinueLater()])
    return PackResult(
        [Text("Hecho")],
        state={},
        actions=[NotifyOwner("greeted", "hecho", ctx.idem.event("notify:greeted"))],
    )


CONTINUATION = Continuation(
    busy=lambda ctx, message: PackResult([Text("Sigo con ello")]),
    expired=lambda ctx, message: PackResult(
        [Text("No he podido")],
        actions=[NotifyOwner("greeted", "sin respuesta", ctx.idem.event("notify:unconfirmed"))],
    ),
)


@pytest.fixture(autouse=True)
def slow_pack(monkeypatch: pytest.MonkeyPatch, tenants: Any) -> None:
    READY_AT["followup"] = 2
    use_pack(monkeypatch, handle_message=slow, continuation=CONTINUATION)


def start(tenants: Any) -> InboundEvent:
    tenants(wa_tenant(owner={"notify": ["greeted"]}))
    reset_registry()
    receive(wa_text("hola"))
    return receive(wa_press("slow"))


def texts() -> list[str]:
    rows = OutboundMessage.objects.using("owner").order_by("created_at", "seq")
    return [str((r.payload or {})["body"]) for r in rows]


def continue_jobs() -> list[Any]:
    return [j for j in jobs() if j[0] == "continue_event"]


def test_the_first_run_answers_and_leaves_the_conversation_busy(tenants: Any) -> None:
    event = start(tenants)
    assert (event.status, event.error) == ("done", "")
    assert bodies(event) == ["Lo estoy haciendo"]
    conv = conversation()
    assert conv.state == {} and conv.pending_event_id == event.id
    assert conv.pending_until is not None
    assert timedelta(minutes=10) < conv.pending_until - timezone.now() < timedelta(minutes=12)
    ((name, lock, args, queue),) = continue_jobs()
    assert args == {"tenant_id": str(tenant().id), "event_id": str(event.id)}
    assert lock.startswith("conv:") and queue == "inbound"
    with connections["owner"].cursor() as cursor:
        cursor.execute(
            "SELECT scheduled_at - now() FROM procrastinate_jobs WHERE task_name=%s", [name]
        )
        row = cursor.fetchone()
    assert row is not None
    (wait,) = row
    assert timedelta(seconds=5) < wait <= timedelta(seconds=CONTINUE_WAITS_S[0])
    assert event.effect_state["continuation"]["step"] == 0
    assert not Notification.objects.using("owner").exists()


def test_the_runs_repeat_the_same_event_and_the_final_one_answers_once(tenants: Any) -> None:
    event = start(tenants)
    continuation.run(tenant().id, event.id)  # followup 1: not yet
    assert texts()[-1] == "Lo estoy haciendo"
    assert len(continue_jobs()) == 2
    assert (
        InboundEvent.objects.using("owner").get(id=event.id).effect_state["continuation"]["step"]
        == 1
    )
    assert conversation().pending_event_id == event.id
    continuation.run(tenant().id, event.id)  # followup 2: done
    assert texts()[-1] == "Hecho"
    assert conversation().pending_event_id is None and conversation().pending_until is None
    (reply,) = OutboundMessage.objects.using("owner").filter(idem_key__contains=":resume:")
    assert reply.idem_key == f"reply:{event.id}:resume:0" and reply.inbound_event_id == event.id
    assert len(continue_jobs()) == 2  # nothing queued after the end
    assert Notification.objects.using("owner").count() == 1
    sent = len(texts())
    continuation.run(tenant().id, event.id)  # a repeated or rescued job
    continuation.run(tenant().id, event.id)
    assert len(texts()) == sent and Notification.objects.using("owner").count() == 1


@pytest.mark.parametrize("what", [wa_text("hola"), wa_text("menú"), wa_press("greet")])
def test_anything_written_meanwhile_gets_the_busy_answer_and_nothing_is_lost(
    tenants: Any, what: bytes
) -> None:
    event = start(tenants)
    during = receive(what)
    assert bodies(during) == ["Sigo con ello"]
    conv = conversation()
    assert conv.pending_event_id == event.id and conv.state == {}
    continuation.run(tenant().id, event.id)
    continuation.run(tenant().id, event.id)
    assert texts()[-1] == "Hecho" and conversation().pending_event_id is None


def test_the_window_ending_without_an_answer_tells_the_contact_and_the_owner(
    tenants: Any,
) -> None:
    READY_AT["followup"] = 99
    event = start(tenants)
    for _ in range(len(CONTINUE_WAITS_S)):
        assert conversation().pending_event_id == event.id
        continuation.run(tenant().id, event.id)
    assert texts()[-1] == "No he podido"
    assert conversation().pending_event_id is None and conversation().state == {}
    assert [n.text for n in Notification.objects.using("owner").all()] == ["sin respuesta"]
    assert len(continue_jobs()) == len(CONTINUE_WAITS_S)  # one per wait, none after
    assert bodies(receive(wa_text("hola")))  # free again


def test_a_lost_job_is_noticed_by_the_next_message(tenants: Any) -> None:
    event = start(tenants)
    with connections["owner"].cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_jobs")
        cursor.execute("UPDATE conversation SET pending_until = now() - interval '1 minute'")
    after = receive(wa_text("hola"))
    assert "No he podido" in texts()
    assert bodies(after) and "Sigo con ello" not in bodies(after)
    assert conversation().pending_event_id is None
    assert Notification.objects.using("owner").filter(text="sin respuesta").count() == 1
    assert event.id != after.id


def test_the_sweep_queues_again_a_pending_operation_with_no_job(tenants: Any) -> None:
    event = start(tenants)
    assert sweeps.sweep_tenant(tenant()).continuation_requeued == 0  # its job is alive
    with connections["owner"].cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_jobs WHERE task_name = 'continue_event'")
    assert sweeps.sweep_tenant(tenant()).continuation_requeued == 1
    ((_, _, args, _),) = continue_jobs()
    assert args["event_id"] == str(event.id)
    assert sweeps.sweep_tenant(tenant()).continuation_requeued == 0


def test_an_operation_with_nothing_to_resume_from_is_released(tenants: Any) -> None:
    event = start(tenants)
    InboundEvent.objects.using("owner").filter(id=event.id).update(effect_state={})
    continuation.run(tenant().id, event.id)
    assert conversation().pending_event_id is None
    assert conversation().pending_until is None
    with connections["owner"].cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_jobs WHERE task_name = 'continue_event'")
    assert sweeps.sweep_tenant(tenant()).continuation_requeued == 0


def test_a_pack_failing_in_a_later_run_ends_it_with_its_expiry_answer(
    tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    event = start(tenants)

    def boom(ctx: PackContext, message: IncomingMessage) -> PackResult:
        raise ValueError("bug")

    use_pack(monkeypatch, handle_message=boom, continuation=CONTINUATION)
    reset_registry()
    continuation.run(tenant().id, event.id)
    assert texts()[-1] == "No he podido" and conversation().pending_event_id is None


def test_a_pack_without_continuation_cannot_ask_for_it(
    tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenants(wa_tenant())
    use_pack(monkeypatch, handle_message=slow, continuation=None)
    reset_registry()
    receive(wa_text("hola"))
    event = receive(wa_press("slow"))
    assert (event.status, event.error) == ("failed", "persist: ValueError")
    assert bodies(event) == [RECOVERY_TEXT]
    assert conversation().pending_event_id is None and continue_jobs() == []


def test_a_tenant_that_cannot_run_keeps_the_marker_until_the_deadline(
    tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    event = start(tenants)
    monkeypatch.setattr("packs.registry.PACKS", {})
    reset_registry()
    continuation.run(tenant().id, event.id)  # its pack cannot run: waits for the tenant
    assert conversation().pending_event_id == event.id and len(continue_jobs()) == 2
    with connections["owner"].cursor() as cursor:
        cursor.execute("UPDATE conversation SET pending_until = now() - interval '1 minute'")
    continuation.run(tenant().id, event.id)
    assert conversation().pending_event_id is None  # let go, nothing said
