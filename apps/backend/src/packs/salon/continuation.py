"""What the salon says while a booking Google has not confirmed is still pending, and
when the wait ends without an answer (ADR-033)."""

from datetime import date, time

from core.actions import NotifyOwner
from core.dates import format_date_es
from core.messages import IncomingMessage
from core.pack import PackContext, PackResult
from core.replies import Text
from packs.salon import booking
from packs.salon.conversation import clean_name
from packs.salon.messages import owner_notice


def busy(ctx: PackContext, message: IncomingMessage) -> PackResult:
    """Anything the contact writes while the booking is being confirmed: the booking is not
    asked for again and nothing is lost."""
    return PackResult(replies=[Text(booking.configuration(ctx).texts.booking_pending)])


def expired(ctx: PackContext, message: IncomingMessage) -> PackResult:
    """Google did not answer in the whole window: the contact is told it could not be
    confirmed (with the business phone) and the owner is asked to look at the calendar,
    since the appointment may or may not exist."""
    cfg = booking.configuration(ctx)
    moving = bool(ctx.state.get("move_source"))
    text = cfg.texts.move_unconfirmed if moving else cfg.texts.booking_unconfirmed
    result = PackResult(replies=[Text(f"{text}\n📞 {cfg.contact_phone}")], state={})
    service = cfg.services.get(str(ctx.state.get("service")))
    if service is None or ctx.contact is None:
        return result
    name = _name(ctx, message)
    try:
        when = (
            f"{format_date_es(date.fromisoformat(ctx.state['day']))} "
            f"{time.fromisoformat(ctx.state['slot']):%H:%M}"
        )
    except KeyError, ValueError:
        when = "fecha desconocida"
    action = "mover una cita" if moving else "una cita nueva"
    # With the kind the owner already chose to receive: a new one has no notice of its own.
    result.actions.append(
        NotifyOwner(
            "booking_moved" if moving else "booking_created",
            owner_notice(
                "⚠️ Cita sin confirmar",
                name,
                f"{service.name} · {when} ({action}). Google no ha respondido en 10 minutos: "
                "la cita puede estar o no en el calendario. Mira la agenda y contesta al cliente.",
            ),
            ctx.idem.event("notify:booking_unconfirmed"),
        )
    )
    return result


def _name(ctx: PackContext, message: IncomingMessage) -> str:
    """The name the booking was asked with: the one typed, the saved one when the contact
    pressed to use it, or the title of the appointment being moved."""
    moved = ctx.state.get("move_name")
    if isinstance(moved, str) and moved:
        return clean_name(moved)
    if message.type == "text" and message.text:
        return clean_name(message.text)
    assert ctx.contact is not None
    return clean_name(ctx.contact.display_name or "") or "Cliente"
