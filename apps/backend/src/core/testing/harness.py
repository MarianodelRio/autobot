"""The conversation harness. Each turn follows `process_event` without
the database: effective state, global commands, the pack, `plan_sends` in strict mode
(a reply out of the common limits fails the test) and the actions. Replies and state go
through JSON, as they would in `outbound_message.payload` and `conversation.state`."""

import itertools
import json
import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from core.actions import (
    Action,
    ContinueLater,
    NotifyOwner,
    RecordMetric,
    SendProactive,
    UpdateContact,
)
from core.conversation import (
    CONTINUE_WAITS_S,
    CONTINUE_WINDOW,
    degraded_result,
    effective_state,
    first_contact_notice,
    is_menu_command,
    menu_message,
    with_notice,
)
from core.errors import TransientError
from core.idem import IdemKeys
from core.limits import MAX_ID_BYTES, plan_sends
from core.messages import IncomingMessage
from core.pack import ContactInfo, Pack, PackContext, PackResult, TenantInfo
from core.proactive import ProactiveMessage
from core.replies import Buttons, List, Reply, Text
from core.serialization import Outbound, dump_outbound, load_outbound
from core.testing.clock import FixedClock
from core.testing.effects import MemoryEffects

type ChannelType = Literal["whatsapp", "telegram"]

DEFAULT_NOW = "2026-10-05T10:00:00+02:00"

# Run on every reply and proactive message of every turn; they raise to fail the test.
# The platform's root conftest.py registers the rendering with both channel adapters here:
# core cannot import them.
RENDER_CHECKS: list[Callable[[Outbound], None]] = []


def sample_tenant(timezone: str = "Europe/Madrid") -> TenantInfo:
    return TenantInfo(
        id=UUID("01920000-0000-7000-8000-00000000000a"),
        slug="demo",
        name="Negocio de prueba",
        timezone=ZoneInfo(timezone),
    )


def sample_contact(channel: ChannelType) -> ContactInfo:
    """A contact as each channel delivers it: WhatsApp gives a phone, Telegram does not."""
    whatsapp = channel == "whatsapp"
    return ContactInfo(
        id=UUID("01920000-0000-7000-8000-00000000000c"),
        external_id="34600000001" if whatsapp else "100000001",
        phone="+34600000001" if whatsapp else None,
        display_name="Lucía",
    )


@dataclass
class _Pending:
    """An operation the pack asked to continue later: what `resume` runs again."""

    event_id: UUID
    message: IncomingMessage
    state: dict[str, Any]
    until: datetime
    step: int = 0


@dataclass
class Turn:
    """What the contact receives after one message, plus the actions it produced."""

    replies: list[Reply]
    actions: list[Action] = field(default_factory=list)

    def expect(
        self,
        *,
        text: str | None = None,
        text_contains: str | None = None,
        buttons: list[str] | None = None,
        rows: list[str] | None = None,
        list_includes: str | None = None,
        nothing: bool = False,
    ) -> Turn:
        """Check the turn and return it, so checks can be chained.

        - `text`: some reply body is exactly this.
        - `text_contains`: some reply body contains this.
        - `buttons`: the titles of the last buttons message, in order.
        - `rows`: the row titles of the last list, in order.
        - `list_includes`: some list row title contains this.
        - `nothing`: no reply at all.
        """
        bodies = [r.body for r in self.replies]
        if nothing:
            self._check(not self.replies, "expected no reply")
        if text is not None:
            self._check(text in bodies, f"no reply body is {text!r}")
        if text_contains is not None:
            self._check(
                any(text_contains in b for b in bodies), f"no reply contains {text_contains!r}"
            )
        if buttons is not None:
            last = [r for r in self.replies if isinstance(r, Buttons)]
            got = [b.title for b in last[-1].buttons] if last else None
            self._check(got == buttons, f"buttons are {got}, expected {buttons}")
        lists = [r for r in self.replies if isinstance(r, List)]
        titles = [[row.title for s in lst.sections for row in s.rows] for lst in lists]
        if rows is not None:
            got_rows = titles[-1] if titles else None
            self._check(got_rows == rows, f"rows are {got_rows}, expected {rows}")
        if list_includes is not None:
            found = any(list_includes in t for ts in titles for t in ts)
            self._check(found, f"no list row contains {list_includes!r}")
        return self

    def _check(self, ok: bool, problem: str) -> None:
        if not ok:
            raise AssertionError(f"{problem}\nReplies:\n{self.describe()}")

    def describe(self) -> str:
        lines: list[str] = []
        for r in self.replies:
            match r:
                case Text():
                    lines.append(f"  Text: {r.body!r}")
                case Buttons():
                    lines.append(f"  Buttons: {r.body!r} {[(b.id, b.title) for b in r.buttons]}")
                case List():
                    items = [(row.id, row.title) for s in r.sections for row in s.rows]
                    lines.append(f"  List: {r.body!r} {items}")
        return "\n".join(lines) or "  (none)"


class Conversation:
    """One contact talking to a pack.

    ```python
    chat = Conversation(toy.pack, channel="telegram")
    chat.send("hola").expect(buttons=["Saludar", "Elegir color"])
    chat.press("greet").expect(text_contains="nombre")
    ```

    `attempts` is how many times a `TransientError` is tried with the same event before
    the degraded text (state kept), as the job retries in production.
    """

    def __init__(
        self,
        pack: Pack,
        *,
        config: BaseModel | None = None,
        data: object | None = None,
        channel: ChannelType = "whatsapp",
        tenant: TenantInfo | None = None,
        calendar: Any = None,
        now: str | datetime = DEFAULT_NOW,
        attempts: int = 1,
        notice: bool = True,
    ) -> None:
        if attempts < 1:
            raise ValueError("attempts must be at least 1")
        self.pack = pack
        self.config = config if config is not None else pack.config_schema()
        self.data = data
        self.channel = channel
        self.tenant = tenant or sample_tenant()
        self.calendar = calendar
        self.clock = FixedClock(_aware(now), self.tenant.timezone)
        self.attempts = attempts
        self.contact = sample_contact(channel)
        self.informed = not notice  # `notice=False`: a contact that was already informed
        self._failed = False
        self.state: dict[str, Any] = {}
        self.state_version: int | None = None
        self.last_inbound_at: datetime | None = None
        self.turns: list[Turn] = []
        self.actions: list[Action] = []
        self.locks: list[str] = []
        self._event_ids = (
            UUID(int=0x0192_0000_0000_7000_8000_0000_0000_0000 + n) for n in itertools.count(1)
        )
        self._effects: dict[str, dict[str, Any]] = {}
        self._pressable: set[str] = set()
        self._last: _Snapshot | None = None
        self._pending: _Pending | None = None

    # ── Driving the conversation ──────────────────────────────────────────

    def now(self, at: str | datetime) -> None:
        self.clock.set(_aware(at))

    def send(self, text: str) -> Turn:
        return self._turn(IncomingMessage("text", text, None, self.clock.now()))

    def press(self, payload: str, *, check: bool = True) -> Turn:
        """Press a button or list row by its id. With `check`, the id must have been
        offered earlier in the conversation (in a reply, or in a proactive message to
        this contact)."""
        if check and payload not in self._pressable:
            raise AssertionError(
                f"{payload!r} was never offered; offered: {sorted(self._pressable)}"
            )
        return self._turn(IncomingMessage("button", None, payload, self.clock.now()))

    def unsupported(self) -> Turn:
        """An audio, image, sticker… which the pack must answer by asking for text."""
        return self._turn(IncomingMessage("unsupported", None, None, self.clock.now()))

    def replay(self) -> Turn:
        """Process the last message again with the same event id, as a retry after the
        worker died between tx1 and tx2: everything the first attempt saved
        (state, contact changes, actions, replies) is undone first. Only the pack's own
        side effects (e.g. a fake calendar) remain, as in production."""
        if self._last is None:
            raise AssertionError("nothing to replay")
        last = self._last
        self.state, self.state_version = last.state, last.state_version
        self.last_inbound_at, self.contact = last.last_inbound_at, last.contact
        self.informed = last.informed
        del self.actions[last.actions :]
        del self.turns[last.turns :]
        self._pressable = set(last.pressable)
        self._pending = _copy_pending(last.pending)
        return self._turn(last.message, last.event_id)

    def run_periodic(self, name: str) -> list[Action]:
        """Run one of the pack's periodic handlers, as `run_periodic` does."""
        (periodic,) = [p for p in self.pack.periodic if p.name == name]
        actions = periodic.handler(self._context(None, {}, IdemKeys(None)))
        self._apply(actions)
        return actions

    @property
    def pending(self) -> bool:
        """An operation is waiting for `resume` (the pack answered `ContinueLater`)."""
        return self._pending is not None

    def resume(self) -> Turn:
        """One run of the pending operation, as the `continue_event` job does: the same
        message, state and event id; a final result ends it, `ContinueLater` again waits
        for the next `resume`, and once the waits or the window (`now`) are spent the pack's
        `continuation.expired` answers."""
        pending = self._pending
        if pending is None or self.pack.continuation is None:
            raise AssertionError("no pending operation to resume")
        ctx = self._context(
            self.contact,
            _json_copy(pending.state),
            IdemKeys(pending.event_id),
            last_attempt=True,
            followup=pending.step + 1,
        )
        try:
            result = self.pack.handle_message(ctx, pending.message)
        except TransientError:
            result = PackResult(actions=[ContinueLater()])
        now = self.clock.now()
        if any(isinstance(a, ContinueLater) for a in result.actions):
            nxt = pending.step + 1
            if (
                nxt < len(CONTINUE_WAITS_S)
                and now + timedelta(seconds=CONTINUE_WAITS_S[nxt]) <= pending.until
            ):
                pending.step = nxt
                turn = Turn([])
                self.turns.append(turn)
                return turn
            return self._expire()
        return self._finish(result)

    def _expire(self) -> Turn:
        pending = self._pending
        assert pending is not None and self.pack.continuation is not None
        ctx = self._context(
            self.contact, _json_copy(pending.state), IdemKeys(pending.event_id), last_attempt=True
        )
        result = self.pack.continuation.expired(ctx, pending.message)
        return self._finish(replace(result, state={}))

    def _finish(self, result: PackResult) -> Turn:
        """The final result of a pending operation: replies, state and actions, as
        `continuation._finish` applies them."""
        planned = plan_sends(list(result.replies), strict=True)
        replies = [_through_json(r) for r in planned]
        for r in replies:
            _render(r)
        if result.state is not None:
            self.state = _json_copy(result.state)
            self.state_version = self.pack.state_version
            self.last_inbound_at = self.clock.now()
        self._pending = None
        self._apply(result.actions)
        self._offer(replies)
        turn = Turn(replies, list(result.actions))
        self.turns.append(turn)
        return turn

    def _offer(self, replies: list[Reply]) -> None:
        for r in replies:
            if isinstance(r, Buttons):
                self._pressable.update(b.id for b in r.buttons)
            elif isinstance(r, List):
                self._pressable.update(row.id for s in r.sections for row in s.rows)

    @property
    def proactive(self) -> list[SendProactive]:
        return [a for a in self.actions if isinstance(a, SendProactive)]

    @property
    def notifications(self) -> list[NotifyOwner]:
        return [a for a in self.actions if isinstance(a, NotifyOwner)]

    @property
    def metrics(self) -> list[RecordMetric]:
        return [a for a in self.actions if isinstance(a, RecordMetric)]

    # ── One turn, in the order of process_event ───────────────────────────

    def _turn(self, message: IncomingMessage, event_id: UUID | None = None) -> Turn:
        event_id = event_id or next(self._event_ids)
        self._last = _Snapshot(
            informed=self.informed,
            message=message,
            event_id=event_id,
            state=_json_copy(self.state),
            state_version=self.state_version,
            last_inbound_at=self.last_inbound_at,
            contact=self.contact,
            actions=len(self.actions),
            turns=len(self.turns),
            pressable=frozenset(self._pressable),
            pending=_copy_pending(self._pending),
        )
        now = self.clock.now()
        lead: list[Reply] = []
        if self._pending is not None and now > self._pending.until:
            lead = self._expire().replies  # its job was lost: ends now, then this message
        busy = self._pending is not None
        effective = effective_state(
            self.state,
            self.state_version,
            self.last_inbound_at,
            pack_state_version=self.pack.state_version,
            timeout_min=self.pack.conversation_timeout_min,
            now=now,
        )
        state = effective.state
        idem = IdemKeys(event_id)
        self._failed = False  # set by `_handle` when it answers with the degraded text
        handled = message
        if busy:
            # Whatever it writes gets the pack's "still on it"; nothing else changes.
            assert self._pending is not None and self.pack.continuation is not None
            ctx = self._context(self.contact, _json_copy(state), idem)
            result = PackResult(replies=self.pack.continuation.busy(ctx, message).replies)
        elif is_menu_command(message):
            state = {}
            handled = menu_message(now)
            result = self._handle(state, handled, idem)
        else:
            result = self._handle(state, message, idem)
        outgoing = [*lead, *([] if busy else effective.notices), *result.replies]
        # The privacy line: below the pack's menu, and below the very first reply; never
        # below an error text (as `process_event`).
        if (result.menu or not self.informed) and not self._failed:
            outgoing = with_notice(outgoing, first_contact_notice(self.tenant))
            self.informed = True

        planned = plan_sends(outgoing, strict=True)
        replies = [_through_json(r) for r in planned]
        for r in replies:
            _render(r)
        later = not busy and any(isinstance(a, ContinueLater) for a in result.actions)
        if not busy:
            new_state = {} if later else state if result.state is None else result.state
            self.state = _json_copy(new_state)  # as stored in conversation.state
            self.state_version = self.pack.state_version
            self.last_inbound_at = now
        self._apply([a for a in result.actions if not isinstance(a, ContinueLater)])
        if later:
            if self.pack.continuation is None:
                raise AssertionError("the pack answers ContinueLater but declares no continuation")
            self._pending = _Pending(
                event_id, handled, _json_copy(state), now + CONTINUE_WINDOW, step=0
            )
        self._offer(replies)
        turn = Turn(replies, list(result.actions))
        self.turns.append(turn)
        return turn

    def _handle(
        self, state: dict[str, Any], message: IncomingMessage, idem: IdemKeys
    ) -> PackResult:
        for attempt in range(1, self.attempts + 1):
            # A fresh copy per attempt: mutating ctx.state must not leak, as in production.
            ctx = self._context(
                self.contact, _json_copy(state), idem, last_attempt=attempt == self.attempts
            )
            try:
                return self.pack.handle_message(ctx, message)
            except TransientError:
                # Retried with the same event; after the last attempt the runtime answers
                # with the degraded text and keeps the state. Any other exception
                # propagates, so a bug fails the test.
                if attempt == self.attempts:
                    break
        self._failed = True
        return degraded_result()

    def _context(
        self,
        contact: ContactInfo | None,
        state: dict[str, Any],
        idem: IdemKeys,
        *,
        last_attempt: bool = False,
        followup: int = 0,
    ) -> PackContext:
        return PackContext(
            tenant=self.tenant,
            config=self.config,
            data=self.data,
            contact=contact,
            state=state,
            clock=self.clock,
            calendar=self.calendar if self.pack.needs_calendar else None,
            lock=self._lock,
            idem=idem,
            effects=MemoryEffects(
                self._effects,
                (
                    f"{self.tenant.id}:{idem.event_id}:{contact.id if contact else None}:"
                    f"{self.channel}:{id(self.calendar)}"
                ),
            )
            if idem.event_id is not None
            else None,
            log=logging.getLogger(f"packs.{self.pack.name}"),
            can_contact_by_phone=self.channel == "whatsapp",
            last_attempt=last_attempt,
            followup=followup,
        )

    def _apply(self, actions: list[Action]) -> None:
        for action in actions:
            match action:
                case UpdateContact():
                    if action.display_name is not None:
                        self.contact = replace(self.contact, display_name=action.display_name)
                case SendProactive():
                    self._check_proactive(action)
                    _render(
                        ProactiveMessage(action.template, action.params, action.button_payloads)
                    )
                    if action.to.contact_id == self.contact.id:
                        self._pressable.update(action.button_payloads)
                case NotifyOwner() | RecordMetric() | ContinueLater():
                    pass
            self.actions.append(action)

    def _check_proactive(self, action: SendProactive) -> None:
        template = action.template
        if template not in self.pack.templates:
            raise AssertionError(f"template {template.name} is not declared in pack.templates")
        if len(action.button_payloads) != len(template.buttons):
            raise AssertionError(f"template {template.name} has {len(template.buttons)} buttons")
        for payload in action.button_payloads:
            if not payload or len(payload.encode()) > MAX_ID_BYTES:
                raise AssertionError(f"button payload of {template.name} is empty or too long")
        if action.not_after is not None and action.not_after.utcoffset() is None:
            raise AssertionError(f"not_after of {template.name} must be timezone-aware")
        n = len(action.params)
        expected = [f"{{{i}}}" for i in range(1, n + 1)]
        if any(p not in template.text for p in expected) or f"{{{n + 1}}}" in template.text:
            raise AssertionError(f"template {template.name} takes other parameters")

    def _lock(self, key: str) -> AbstractContextManager[None]:
        self.locks.append(key)
        return _no_lock()


@dataclass(frozen=True)
class _Snapshot:
    """What `replay` needs to undo a turn."""

    informed: bool
    message: IncomingMessage
    event_id: UUID
    state: dict[str, Any]
    state_version: int | None
    last_inbound_at: datetime | None
    contact: ContactInfo
    actions: int
    turns: int
    pressable: frozenset[str]
    pending: _Pending | None = None


@contextmanager
def _no_lock() -> Iterator[None]:
    yield


def _render(out: Outbound) -> None:
    for check in RENDER_CHECKS:
        check(out)


def _copy_pending(pending: _Pending | None) -> _Pending | None:
    return None if pending is None else replace(pending, state=_json_copy(pending.state))


def _aware(at: str | datetime) -> datetime:
    return datetime.fromisoformat(at) if isinstance(at, str) else at


def _json_copy(state: dict[str, Any]) -> dict[str, Any]:
    """As PostgreSQL's jsonb stores it (which also rejects NaN)."""
    copied: dict[str, Any] = json.loads(json.dumps(state, allow_nan=False))
    return copied


def _through_json(reply: Reply) -> Reply:
    out = load_outbound(json.loads(json.dumps(dump_outbound(reply))))
    assert not isinstance(out, ProactiveMessage)
    return out
