"""Spanish texts of the salon pack, configurable per tenant."""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from core.dates import format_date_es
from core.proactive import TemplateSpec


class SalonTexts(BaseModel):
    model_config = ConfigDict(
        str_max_length=512, str_min_length=1, str_strip_whitespace=True, extra="forbid"
    )
    welcome: str = "💈 ¡Bienvenido! ¿En qué podemos ayudarte hoy?"
    name_prompt: str = "¿A nombre de quién reservamos? Escribe tu nombre."
    name_text_only: str = "Por favor, escribe tu nombre en un mensaje de texto 🙂"
    no_slots: str = "No hay horarios disponibles para ese día. Prueba con otro día."
    no_days: str = (
        "Ahora mismo no hay ningún día con horarios disponibles. Inténtalo más adelante o llámanos."
    )
    unsupported: str = (
        "No puedo leer audios, imágenes ni stickers 🙂 Usa las opciones o escribe *menú*."
    )
    list_hint: str = "Elige una opción de la lista o escribe *menú*."
    button_hint: str = "Elige una opción pulsando un botón o escribe *menú*."
    past_booking: str = "Esa cita ya ha pasado, así que no se puede cambiar ni cancelar."
    cancel_kept: str = "Perfecto, tu cita sigue en pie ✅"
    slot_taken: str = "Ese horario ya no está disponible"
    no_bookings: str = "No tienes ninguna cita próxima."
    cancelled: str = "Tu cita ha sido cancelada ✅"
    missing: str = "No se encontró esa cita."
    confirmed: str = "¡Tu cita está confirmada! ✅"
    moved: str = "Tu cita ha sido movida ✅"
    move_same_slot: str = "Ya tienes la cita a esa hora. Elige otra para moverla."
    booking_confirming: str = (
        "⏳ Estoy confirmando tu cita. Está tardando un poco más de lo normal: "
        "te escribo en unos minutos. No hace falta que la pidas otra vez."
    )
    move_confirming: str = (
        "⏳ Estoy confirmando el cambio de tu cita. Está tardando un poco más de lo normal: "
        "te escribo en unos minutos. No hace falta que lo pidas otra vez."
    )
    booking_pending: str = (
        "Sigo confirmando tu cita, te aviso enseguida. No hace falta que hagas nada."
    )
    booking_unconfirmed: str = (
        "No hemos podido confirmar tu cita. Por favor, llámanos y lo vemos enseguida."
    )
    move_unconfirmed: str = (
        "No hemos podido confirmar el cambio de tu cita; la que tenías sigue como estaba. "
        "Por favor, llámanos y lo vemos enseguida."
    )
    move_cancel_failed: str = (
        "Tu nueva cita está reservada. No hemos podido cancelar la anterior; "
        "hemos avisado al negocio."
    )


TEMPLATE_CONFIRMATION = TemplateSpec(
    name="confirmacion_cita",
    language="es_ES",
    text=(
        "Hola {1}, tu cita ha sido confirmada para el {2} a las {3}. "
        "Si necesitas cancelarla, pulsa el botón."
    ),
    buttons=["Cancelar cita"],
)
TEMPLATE_REMINDER = TemplateSpec(
    name="recordatorio_cita",
    language="es_ES",
    text="Recuerda que tienes cita el {1} a las {2}. ¿Confirmas tu asistencia?",
    buttons=["Confirmar", "Cancelar"],
)


def owner_notice(title: str, name: str, detail: str) -> str:
    """Bold title plus client and detail, for the owner's Telegram notices."""
    return f"*{title}*\n{name} — {detail}"


def format_price_es(price: Decimal) -> str:
    """'15 €' with no decimals, '15,50 €' otherwise (comma, always two): the Spanish
    convention, used wherever a service's price is shown."""
    if price == price.to_integral_value():
        return f"{int(price)} €"
    return f"{price:.2f} €".replace(".", ",")


def booking_text(prefix: str, service_name: str, price: Decimal | None, at: datetime) -> str:
    cost = f" — {format_price_es(price)}" if price is not None else ""
    return (
        f"{prefix}\n\n✂️ {service_name}{cost}\n"
        f"📅 {format_date_es(at.date()).capitalize()}\n🕒 {at:%H:%M}\n\n¡Te esperamos!"
    )
