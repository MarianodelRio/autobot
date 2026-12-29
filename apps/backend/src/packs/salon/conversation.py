"""Salon state machine on PackContext; JSON state, no channel or database imports."""

import re
from collections.abc import Callable, Mapping
from datetime import date, time
from typing import Any

from core.actions import ContinueLater, NotifyOwner, UpdateContact
from core.dates import format_date_es, format_date_es_short, weekday_es
from core.errors import PermanentError, TransientError
from core.limits import MAX_ID_BYTES, MAX_INTERACTIVE_BODY, MAX_ROW_TITLE, utf16_len
from core.messages import IncomingMessage
from core.pack import PackContext, PackResult
from core.phone import event_belongs
from core.replies import Reply, Row, Text
from core.text import fold, normalize
from core.ui import button, buttons_msg, row, trunc
from packs.salon import booking
from packs.salon import interactive as ui
from packs.salon.config import SalonConfig
from packs.salon.messages import booking_text, owner_notice
from packs.salon.parser import parse_name, parse_service_title
from packs.salon.slots import split_periods

# Words that are never a name: they leave the booking and go back to the menu.
_ESCAPE_WORDS = frozenset(
    {
        "cancelar",
        "cancela",
        "cancelo",
        "volver",
        "vuelve",
        "atras",
        "salir",
        "sal",
        "no",
        "nada",
        "menu",
        "inicio",
        "hola",
        "buenas",
        "adios",
        "gracias",
        "ayuda",
        "stop",
    }
)
# Steps that wait for a choice among options shown: text there re-shows the step.
_TAKES_TEXT = frozenset({"BOOK_NAME", "CANCEL_CONFIRM"})  # their handlers read free text
_CHOICE_STEPS = frozenset(
    {
        "BOOK_SERVICE",
        "BOOK_DAY",
        "BOOK_PERIOD",
        "BOOK_HOUR",
        "MOVE_SELECT",
        "CANCEL_SELECT",
        "CANCEL_CONFIRM",
    }
)
# Choice steps shown as buttons, not a list: their free-text hint says "pulsa", not "lista".
_BUTTON_STEPS = frozenset({"BOOK_PERIOD", "CANCEL_CONFIRM"})


def clean_name(raw: str) -> str:
    """The name as it will be stored: no markup characters or line breaks, one space."""
    return " ".join(re.sub(r"[*_`~\r\n\t]", " ", raw).split())


def _page(value: str, prefix: str) -> int | None:
    """The page number after `prefix` (e.g. `"days_page:"`), or `None` for a
    malformed payload (not a plain, bounded decimal): never raises `ValueError`."""
    raw = value.removeprefix(prefix)
    return int(raw) if raw.isdecimal() and len(raw) <= 4 else None


def _day_row(d: date) -> Row:
    """A day's row, with the long Spanish label ('Lunes 23 de marzo') unless it would
    be truncated mid-word (over 24 UTF-16 units): then the abbreviated form fits."""
    long = format_date_es(d).capitalize()
    label = long if utf16_len(long) <= MAX_ROW_TITLE else format_date_es_short(d).capitalize()
    return row(f"day_{d.isoformat()}", label)


class Turn:
    def __init__(self, ctx: PackContext) -> None:
        self.ctx = ctx
        self.cfg = booking.configuration(ctx)
        self.state: dict[str, Any] = dict(ctx.state)

    def result(self, reply: Reply, *, reset: bool = False) -> PackResult:
        return PackResult(replies=[reply], state={} if reset else self.state)

    def menu(self) -> PackResult:
        result = self.result(ui.menu(self.cfg), reset=True)
        result.menu = True  # the platform adds the privacy line below it
        return result

    def event_mode(self) -> bool:
        return self.state.get("mode") == "event"

    def days(self, page: int = 0, *, refresh: bool = False) -> PackResult:
        if refresh:
            self.state["days"] = [
                d.isoformat()
                for d in booking.available_days(
                    self.ctx,
                    self.state["service"],
                    event=self.event_mode(),
                    exclude=self.state.get("move_source"),
                )
            ]
        self.state["step"] = "BOOK_DAY"
        if not self.state.get("days"):
            text = f"{self.cfg.texts.no_days}\n📞 {self.cfg.contact_phone}"
            return self.result(ui.back(text), reset=True)
        self.state["day_page"] = page
        rows = [_day_row(date.fromisoformat(d)) for d in self.state["days"]]
        return self.result(
            ui.listing("Selecciona el día para tu cita:", rows, page=page, prefix="days_page")
        )

    def hours(
        self, *, refresh: bool = False, period: str | None = None, page: int = 0
    ) -> PackResult:
        day = date.fromisoformat(self.state["day"])
        if refresh:
            available, ranges = booking.availability(
                self.ctx,
                day,
                self.state["service"],
                event=self.event_mode(),
                exclude=self.state.get("move_source"),
            )
            self.state["all_slots"] = [slot.strftime("%H:%M") for slot in available]
            self.state["ranges"] = ranges
        slots = [time.fromisoformat(s) for s in self.state.get("all_slots", [])]
        if not slots:
            result = self.days(refresh=True)
            if self.state.get("days"):  # the chosen day filled up; others remain
                result.replies.insert(0, Text(self.cfg.texts.no_slots))
            return result
        morning, afternoon = split_periods(
            slots, self.state.get("ranges", self.cfg.spans(day, event=self.event_mode()))
        )
        if len(slots) > 8 and morning and afternoon and period is None:
            self.state["step"] = "BOOK_PERIOD"
            return self.result(
                buttons_msg(
                    "¿Prefieres mañana o tarde?",
                    [
                        button("period_morning", "Mañana"),
                        button("period_afternoon", "Tarde"),
                        button("back_to_day", "📅 Cambiar día"),
                    ],
                    footer=ui.FOOTER_STEP,
                )
            )
        selected = morning if period == "morning" else afternoon if period == "afternoon" else slots
        self.state.update(
            step="BOOK_HOUR",
            slots=[s.strftime("%H:%M") for s in selected],
            period=period,
            hour_page=page,
        )
        rows = [row(f"hour_{s:%H:%M}", f"🕒 {s:%H:%M}") for s in selected]
        # The question was asked (`period` is set): the back row lets the client change
        # turn instead of day, and repeats it with the gaps recalculated.
        back_id = "back_to_period" if period is not None else "back_to_day"
        back_title = "↩️ Cambiar turno" if period is not None else "↩️ Volver"
        return self.result(
            ui.listing(
                "Selecciona la hora:",
                rows,
                page=page,
                prefix="hours_page",
                back_id=back_id,
                back_title=back_title,
            )
        )

    def owns(self, event: Any) -> bool:
        contact = self.ctx.contact
        assert contact is not None
        return bool(
            event is not None
            and not event.all_day
            and event_belongs(
                event.private,
                event.description,
                str(contact.id),
                contact.phone,
                contact.external_id,
                [str(key) for key in contact.alias_ids],
            )
        )

    def appointments(self, mode: str, page: int = 0, *, refresh: bool = True) -> PackResult:
        if refresh:
            events = booking.contact_events(self.ctx)
            self.state = {
                "step": f"{mode.upper()}_SELECT",
                "appointments": [e.gcal_id for e in events],
                "appointment_labels": [f"{e.start:%d/%m/%Y %H:%M}" for e in events],
                "appointment_details": [self._appointment_detail(e) for e in events],
            }
        if not self.state["appointments"]:
            return self.result(ui.back(self.cfg.texts.no_bookings), reset=True)
        self.state["select_page"] = page
        labels = self.state["appointment_labels"]
        details = self.state.get("appointment_details", [])
        rows = [
            row(f"{mode}_appt:{i}", label, details[i] if i < len(details) else None)
            for i, label in enumerate(labels)
        ]
        return self.result(
            ui.listing("¿Qué cita quieres elegir?", rows, page=page, prefix=f"{mode}_page")
        )

    def _appointment_detail(self, event: Any) -> str:
        """Service and weekday shown next to an appointment in the move/cancel list,
        e.g. 'Corte de pelo · martes'."""
        service_key, _ = parse_service_title(
            event.summary, {k: s.name for k, s in self.cfg.services.items()}
        )
        service_name = self.cfg.services[service_key].name if service_key else "Cita"
        return f"{service_name} · {weekday_es(event.start.date())}"

    def cancel(self, gcal_id: str) -> PackResult:
        if self.ctx.effects is None:
            raise PermanentError("Cancellation requires an effect journal")
        key, authorization = f"cancel:{gcal_id}", {"target": gcal_id}
        previous = self.ctx.effects.get(key)
        event = booking.calendar(self.ctx).get_event(gcal_id)
        notice = "Cita cancelada"
        if event is not None:
            if not self.owns(event):
                return self.result(ui.back(self.cfg.texts.missing), reset=True)
            if event.start < self.ctx.clock.now():
                return self.result(ui.back(self.cfg.texts.past_booking), reset=True)
            service_key, _ = parse_service_title(
                event.summary, {k: s.name for k, s in self.cfg.services.items()}
            )
            service_name = self.cfg.services[service_key].name if service_key else "cita"
            client_name = parse_name(event.description) or "Cliente"
            notice = owner_notice(
                "❌ Cita cancelada", client_name, f"{service_name} · {event.start:%d/%m %H:%M}"
            )
            # Record verified ownership before deletion, in a separate short transaction.
            self.ctx.effects.put(key, authorization)
            booking.calendar(self.ctx).cancel_event(gcal_id)
            booking.invalidate_day(self.ctx, event.start.date())
        elif previous != authorization:
            return self.result(ui.back(self.cfg.texts.missing), reset=True)
        result = self.result(ui.back(self.cfg.texts.cancelled), reset=True)
        result.actions.append(
            NotifyOwner(
                "booking_cancelled",
                notice,
                self.ctx.idem.event("notify:booking_cancelled"),
            )
        )
        return result

    def ask_cancel(self, gcal_id: str) -> PackResult:
        """A tap on an appointment never cancels it by itself: ask first."""
        event = booking.calendar(self.ctx).get_event(gcal_id)
        if not self.owns(event):
            return self.result(ui.back(self.cfg.texts.missing), reset=True)
        assert event is not None
        if event.start < self.ctx.clock.now():
            return self.result(ui.back(self.cfg.texts.past_booking), reset=True)
        service_key, _ = parse_service_title(
            event.summary, {k: s.name for k, s in self.cfg.services.items()}
        )
        service_name = self.cfg.services[service_key].name if service_key else "tu cita"
        label = f"{service_name} del {format_date_es(event.start.date())} a las {event.start:%H:%M}"
        self.state = {"step": "CANCEL_CONFIRM", "target": gcal_id, "label": label}
        return self.result(ui.confirm_cancel(label))

    def proactive(self, value: str) -> PackResult:
        operation, _, gcal_id = value.partition(":")
        if not gcal_id or len(value.encode()) > MAX_ID_BYTES:
            return self.result(ui.back(self.cfg.texts.missing), reset=True)
        if operation != "reminder_confirm":
            return self.cancel(gcal_id)
        event = booking.calendar(self.ctx).get_event(gcal_id)
        if not self.owns(event):
            return self.result(ui.back(self.cfg.texts.missing), reset=True)
        assert event is not None
        if event.start < self.ctx.clock.now():
            return self.result(ui.back(self.cfg.texts.past_booking), reset=True)
        booking.calendar(self.ctx).patch_description(gcal_id, {"Estado": "confirmada"})
        return self.result(ui.back(self.cfg.texts.confirmed), reset=True)

    def create(self, name: str) -> PackResult:
        day, slot = date.fromisoformat(self.state["day"]), time.fromisoformat(self.state["slot"])
        moving = self.state.get("move_source")
        source = None
        try:
            if moving:
                source = booking.calendar(self.ctx).get_event(moving)
                if source is not None and not self.owns(source):
                    return self.result(ui.back(self.cfg.texts.missing), reset=True)
                if source is not None and source.start < self.ctx.clock.now():
                    return self.result(ui.back(self.cfg.texts.past_booking), reset=True)
                if source is not None and (source.start.date(), source.start.time()) == (day, slot):
                    # The exact slot it already occupies: `hours()` excludes it, but a
                    # stale button could still send it here.
                    result = self.hours(refresh=True)
                    result.replies.insert(0, Text(self.cfg.texts.move_same_slot))
                    return result
                if (
                    source is None
                    and booking.calendar(self.ctx).get_event(booking.event_id(self.ctx, "move"))
                    is None
                ):
                    return self.result(ui.back(self.cfg.texts.missing), reset=True)
            event = booking.reserve(
                self.ctx,
                day,
                slot,
                self.state["service"],
                name,
                event=self.event_mode(),
                operation="move" if moving else "booking",
                exclude=moving,
            )
        except booking.SlotTaken:
            result = self.hours(refresh=True)
            result.replies.insert(0, Text(self.cfg.texts.slot_taken))
            return result
        except TransientError:
            if not self.ctx.last_attempt:
                raise
            return self.unconfirmed(moving=bool(moving))
        prefix = self.cfg.texts.moved if moving else self.cfg.texts.confirmed
        kind = "booking_moved" if moving else "booking_created"
        cancel_failed = False
        if moving:
            try:
                booking.calendar(self.ctx).cancel_event(moving)
            except PermanentError, TransientError:
                cancel_failed = True
                self.ctx.log.warning("Move created; source cancellation failed")
            else:
                if source is not None:
                    booking.invalidate_day(self.ctx, source.start.date())
        svc = self.cfg.services[self.state["service"]]
        when = f"{event.start:%d/%m %H:%M}"
        if moving and source is not None:
            detail = f"{svc.name} · {source.start:%d/%m %H:%M} → {when}"
        else:
            detail = f"{svc.name} · {when}"
        title = "🔄 Cita movida" if moving else "✅ Nueva cita"
        result = self.result(
            ui.back(booking_text(prefix, svc.name, svc.price_eur, event.start)), reset=True
        )
        # Moving keeps the contact's name: `name` may be the title of a manual event.
        result.actions = [] if moving else [UpdateContact(display_name=name)]
        result.actions.append(
            NotifyOwner(
                kind,
                owner_notice(title, name, detail),
                self.ctx.idem.event(f"notify:{kind}"),
            )
        )
        if cancel_failed:
            result.replies.append(Text(self.cfg.texts.move_cancel_failed))
            old_when = f"{source.start:%d/%m %H:%M}" if source is not None else "la cita anterior"
            result.actions.append(
                NotifyOwner(
                    "move_cancel_failed",
                    owner_notice(
                        "⚠️ Revisar",
                        name,
                        f"nueva cita {svc.name} · {when}; no se pudo cancelar la anterior "
                        f"({old_when})",
                    ),
                    self.ctx.idem.event("notify:move_cancel_failed"),
                )
            )
        return result

    def unconfirmed(self, *, moving: bool) -> PackResult:
        """The last attempt could not tell whether Google saved the appointment: say it is
        being confirmed (never that it failed) and have the platform run this same message
        again later. Nothing else is asked or created meanwhile, and the next run finds the
        appointment by its id if it exists. The runs after the first say nothing."""
        if self.ctx.followup:
            return PackResult(actions=[ContinueLater()])
        text = self.cfg.texts.move_confirming if moving else self.cfg.texts.booking_confirming
        return PackResult(replies=[Text(text)], state={}, actions=[ContinueLater()])

    def handle(self, message: IncomingMessage) -> PackResult:
        assert self.ctx.contact is not None
        value = message.payload or ""
        step = self.state.get("step", "MENU")
        if message.type == "unsupported":
            if step == "BOOK_NAME":
                return self._name_prompt(self.cfg.texts.name_text_only)
            result = self._redisplay()
            result.replies.insert(0, Text(self.cfg.texts.unsupported))
            return result
        if value == "back_to_menu":
            return self.menu()
        if message.type == "text" and step not in _TAKES_TEXT:
            return self._text_reply(step)
        handler = _STEPS.get(step)
        return handler(self, message, value) if handler else self.menu()

    def _text_reply(self, step: str) -> PackResult:
        """Free text where a choice is expected."""
        if step in _CHOICE_STEPS:
            # Not a menu word: keep the contact's progress and show the step again.
            result = self._redisplay()
            hint = self.cfg.texts.button_hint if step in _BUTTON_STEPS else self.cfg.texts.list_hint
            result.replies.insert(0, Text(hint))
            return result
        return self.menu()

    def _on_menu(self, message: IncomingMessage, value: str) -> PackResult:
        if value in ("menu_cancel", "menu_move"):
            return self.appointments(value.removeprefix("menu_"))
        if value == "menu_info" and self.cfg.info_text:
            result = self.result(ui.back("¿Necesitas algo más?"), reset=True)
            result.replies.insert(0, Text(self.cfg.info_text))
            return result
        if value in ("menu_book", "menu_book_event"):
            return self._start_booking(event=value == "menu_book_event")
        return self.menu()

    def _start_booking(self, *, event: bool) -> PackResult:
        if event and not self.cfg.special_event.active:
            return self.menu()
        try:
            count = len(booking.contact_events(self.ctx))
        except TransientError, PermanentError:
            count = 0  # Deliberately fails open, only on the limit check.
        if count >= self.cfg.max_active_bookings:
            return self.result(
                ui.back(
                    f"Ya tienes {self.cfg.max_active_bookings} citas reservadas, que es el máximo."
                ),
                reset=True,
            )
        self.state = {"step": "BOOK_SERVICE", "mode": "event" if event else "book"}
        return self.result(ui.services(self.cfg))

    def _on_select(self, message: IncomingMessage, value: str) -> PackResult:
        mode = "cancel" if self.state["step"] == "CANCEL_SELECT" else "move"
        if value.startswith(f"{mode}_page:"):
            page = _page(value, f"{mode}_page:")
            return self.appointments(mode, page, refresh=False) if page is not None else self.menu()
        if not value.startswith(f"{mode}_appt:"):
            return self.menu()
        raw_index = value.rsplit(":", 1)[1]
        if not raw_index.isdecimal() or len(raw_index) > 4:
            return self.menu()
        index = int(raw_index)
        if index >= len(self.state["appointments"]):
            return self.menu()
        gcal_id = self.state["appointments"][index]
        if mode == "cancel":
            return self.ask_cancel(gcal_id)
        return self._select_appointment(gcal_id)

    def _select_appointment(self, gcal_id: str) -> PackResult:
        """The contact picked an appointment to move: start the booking flow for it."""
        source = booking.calendar(self.ctx).get_event(gcal_id)
        if not self.owns(source):
            return self.result(ui.back(self.cfg.texts.missing), reset=True)
        assert source is not None
        if source.start < self.ctx.clock.now():
            return self.result(ui.back(self.cfg.texts.past_booking), reset=True)
        _, title_name = parse_service_title(
            source.summary, {k: s.name for k, s in self.cfg.services.items()}
        )
        day = source.start.date()
        # A move only takes the "event" mode when the appointment's own hour only
        # exists because of the special event (outside, or on a day closed in, the
        # normal opening hours): otherwise it moves like any other, to any open day.
        in_event = (
            self.cfg.special_event.active
            and day in self.cfg.special_event.days
            and not self.cfg.in_normal_hours(day, source.start.time())
        )
        self.state = {
            "step": "BOOK_SERVICE",
            "mode": "event" if in_event else "move",
            "move_source": gcal_id,
            # A manual appointment whose title isn't "<Servicio> - <Nombre>" keeps
            # its original title instead of becoming "<Servicio> - Cliente": it is
            # found the same way either way (fp_contact, waid or phone), and the
            # title change is otherwise only cosmetic.
            "move_name": parse_name(source.description)
            or title_name
            or source.summary
            or "Cliente",
        }
        result = self.result(ui.services(self.cfg))
        result.replies.insert(
            0,
            Text(f"📦 Vas a mover tu cita del {format_date_es(day)} a las {source.start:%H:%M}."),
        )
        return result

    def _on_cancel_confirm(self, message: IncomingMessage, value: str) -> PackResult:
        if value == "cancel_yes" and isinstance(self.state.get("target"), str):
            return self.cancel(self.state["target"])
        if value == "cancel_no":
            return self.result(ui.back(self.cfg.texts.cancel_kept), reset=True)
        return self._text_reply("CANCEL_CONFIRM") if message.type == "text" else self.menu()

    def _on_service(self, message: IncomingMessage, value: str) -> PackResult:
        if not value.startswith("service_"):
            return self.menu()
        key = value.removeprefix("service_")
        if key not in self.cfg.services:
            return self.menu()
        self.state["service"] = key
        return self.days(refresh=True)

    def _on_day(self, message: IncomingMessage, value: str) -> PackResult:
        if value == "back_to_period":
            # A duplicate delivery of the "Cambiar turno" press: this step is already
            # where it led (the day filled up), so it just repeats it, never the menu.
            return self.days(refresh=True)
        if value.startswith("days_page:"):
            page = _page(value, "days_page:")
            return self.days(page) if page is not None else self.menu()
        day = value.removeprefix("day_")
        if day not in self.state.get("days", []):
            return self.menu()
        # The list may have been shown before midnight: a day already gone has no
        # slot left (`compute_slots` filters by `now`) and `hours()` would notice
        # and refresh anyway, but checking first skips that Calendar round-trip.
        if date.fromisoformat(day) < self.ctx.clock.now().date():
            return self.days(refresh=True)
        self.state["day"] = day
        return self.hours(refresh=True)

    def _on_period(self, message: IncomingMessage, value: str) -> PackResult:
        if value == "back_to_day":
            return self.days(refresh=True)
        if value == "back_to_period":
            # A duplicate delivery of the "Cambiar turno" press: this step is already
            # where it led (the question was asked again), so it just repeats it,
            # never the menu.
            return self.hours(refresh=True)
        if value in ("period_morning", "period_afternoon"):
            return self.hours(period=value.removeprefix("period_"))
        return self.menu()

    def _on_hour(self, message: IncomingMessage, value: str) -> PackResult:
        if value == "back_to_day":
            return self.days(refresh=True)
        if value == "back_to_period":
            return self.hours(refresh=True)
        if value.startswith("hours_page:"):
            page = _page(value, "hours_page:")
            if page is None:
                return self.menu()
            return self.hours(period=self.state.get("period"), page=page)
        slot = value.removeprefix("hour_")
        if slot not in self.state.get("slots", []):
            return self.menu()
        self.state.update(step="BOOK_NAME", slot=slot)
        if self.state.get("move_source"):
            return self.create(self.state.get("move_name", "Cliente"))
        return self._name_prompt()

    def _known_name(self) -> str | None:
        """The contact's saved display name, offered as "Usar <nombre>" — never an
        escape word: a channel profile name can be anything, including one of those,
        and offering it as a name would let a tap silently leave the booking."""
        assert self.ctx.contact is not None
        known = clean_name(self.ctx.contact.display_name or "")
        if normalize(known) in _ESCAPE_WORDS:
            return None
        return known if self._name_problem(known) is None else None

    @staticmethod
    def _name_problem(name: str) -> str | None:
        """Why `name` cannot be used (None if it can). `[cfg]` would forge a calendar
        configuration event; escape words are the contact trying to leave."""
        if not 2 <= len(name) <= 100 or "[cfg]" in fold(name):
            return "Escribe un nombre de entre 2 y 100 caracteres."
        if not any(c.isalpha() for c in name):
            return "El nombre debe incluir al menos una letra. Escríbelo de nuevo."
        return None

    def _name_prompt(self, notice: str | None = None) -> PackResult:
        text = self.cfg.texts.name_prompt
        # `notice` and `name_prompt` are each up to 512 chars (SalonTexts): together they
        # can pass MAX_INTERACTIVE_BODY, so the combined body is cut, never the button.
        body = trunc(f"{notice}\n\n{text}" if notice else text, MAX_INTERACTIVE_BODY)
        return self.result(ui.name_prompt(body, self._known_name()))

    def _on_name(self, message: IncomingMessage, value: str) -> PackResult:
        if value == "use_name":
            raw = self._known_name() or ""
            if not raw:
                return self._name_prompt()
        elif message.type == "text":
            raw = message.text or ""
        else:
            return self._name_prompt(self.cfg.texts.name_text_only)
        name = clean_name(raw)
        if normalize(name) in _ESCAPE_WORDS:
            return self.menu()
        problem = self._name_problem(name)
        if problem:
            return self._name_prompt(problem)
        return self.create(name)

    def _redisplay(self) -> PackResult:
        """Re-show the current step's own prompt, instead of dropping the contact's
        progress back to the menu, when the message itself could not be understood
        (a photo or audio: `message.type == "unsupported"`)."""
        step = self.state.get("step", "MENU")
        if step == "BOOK_SERVICE":
            return self.result(ui.services(self.cfg))
        if step == "BOOK_DAY":
            return self.days(self.state.get("day_page", 0))
        if step == "BOOK_PERIOD":
            return self.hours()
        if step == "BOOK_HOUR":
            return self.hours(period=self.state.get("period"), page=self.state.get("hour_page", 0))
        if step == "BOOK_NAME":
            return self._name_prompt()
        if step in ("MOVE_SELECT", "CANCEL_SELECT"):
            mode = step.removesuffix("_SELECT").lower()
            return self.appointments(mode, self.state.get("select_page", 0), refresh=False)
        if step == "CANCEL_CONFIRM":
            return self.result(ui.confirm_cancel(self.state["label"]))
        return self.menu()


# Step -> handler of what the contact sent there. Handlers see the message and its payload.
_STEPS: dict[str, Callable[[Turn, IncomingMessage, str], PackResult]] = {
    "MENU": Turn._on_menu,
    "BOOK_SERVICE": Turn._on_service,
    "BOOK_DAY": Turn._on_day,
    "BOOK_PERIOD": Turn._on_period,
    "BOOK_HOUR": Turn._on_hour,
    "BOOK_NAME": Turn._on_name,
    "MOVE_SELECT": Turn._on_select,
    "CANCEL_SELECT": Turn._on_select,
    "CANCEL_CONFIRM": Turn._on_cancel_confirm,
}


def _is_strings(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _valid_select(state: Mapping[str, Any], cfg: SalonConfig) -> bool:
    return (
        _is_strings(state.get("appointments"))
        and _is_strings(state.get("appointment_labels"))
        and len(state["appointments"]) == len(state["appointment_labels"])
    )


def _valid_confirm(state: Mapping[str, Any], cfg: SalonConfig) -> bool:
    return isinstance(state.get("target"), str) and isinstance(state.get("label"), str)


def _valid_day(state: Mapping[str, Any], cfg: SalonConfig) -> bool:
    return (
        state["service"] in cfg.services
        and isinstance(state["days"], list)
        and all(isinstance(d, str) and date.fromisoformat(d) for d in state["days"])
    )


def _times_ok(state: Mapping[str, Any], *keys: str) -> bool:
    return all(time.fromisoformat(slot) for key in keys for slot in state[key])


def _valid_period(state: Mapping[str, Any], cfg: SalonConfig) -> bool:
    date.fromisoformat(state["day"])
    return state["service"] in cfg.services and _times_ok(state, "all_slots")


def _valid_hour(state: Mapping[str, Any], cfg: SalonConfig) -> bool:
    date.fromisoformat(state["day"])
    return state["service"] in cfg.services and _times_ok(state, "all_slots", "slots")


def _valid_name(state: Mapping[str, Any], cfg: SalonConfig) -> bool:
    date.fromisoformat(state["day"])
    return state["service"] in cfg.services and bool(time.fromisoformat(state["slot"]))


def _always(state: Mapping[str, Any], cfg: SalonConfig) -> bool:
    return True


# Step -> check that the stored state has what the step needs (it comes from JSON that
# may be stale or damaged). A step missing here is invalid.
_VALIDATORS: dict[str, Callable[[Mapping[str, Any], SalonConfig], bool]] = {
    "MENU": _always,
    "BOOK_SERVICE": _always,
    "MOVE_SELECT": _valid_select,
    "CANCEL_SELECT": _valid_select,
    "CANCEL_CONFIRM": _valid_confirm,
    "BOOK_DAY": _valid_day,
    "BOOK_PERIOD": _valid_period,
    "BOOK_HOUR": _valid_hour,
    "BOOK_NAME": _valid_name,
}


def valid_state(turn: Turn) -> bool:
    validator = _VALIDATORS.get(turn.state.get("step", "MENU"))
    if validator is None:
        return False
    try:
        return validator(turn.state, turn.cfg)
    except KeyError, ValueError, TypeError:
        return False


def handle(ctx: PackContext, message: IncomingMessage) -> PackResult:
    turn = Turn(ctx)
    if message.payload and message.payload.partition(":")[0] in (
        "reminder_confirm",
        "reminder_cancel",
        "booking_cancel",
    ):
        return turn.proactive(message.payload)
    if turn.state.get("mode") == "event" and not turn.cfg.special_event.active:
        return turn.menu()
    if not valid_state(turn):
        return turn.menu()
    # Parse callback pages separately: service failures and programming errors must
    # reach the runtime's recovery/retry handling instead of being hidden as navigation.
    if message.payload and "_page:" in message.payload:
        page = message.payload.rsplit(":", 1)[-1]
        if not page.isdecimal() or len(page) > 4:
            return turn.menu()
    return turn.handle(message)
