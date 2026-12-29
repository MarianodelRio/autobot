"""Verificación de extremo a extremo del alta y uso de un negocio salon real: une las
piezas reales de plataforma y pack (alta desde plantilla, activación, motor de
conversación, barrido periódico y resumen del dueño), simulando solo Google Calendar y
Meta. Lee antes `test_unconfirmed.py` (confirmaciones y continuaciones) y
`test_salon_sweep.py` (barrido real sobre la cola de salida)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid7

import httpx
import pytest
from django.utils import timezone

from autobot.panel.services import forms
from autobot.runtime import context, periodic, summary
from autobot.runtime.models import InboundEvent, Notification, OutboundMessage, OwnerLink
from autobot.tenancy import activation, store
from core.conversation import CONTINUE_WAITS_S
from core.errors import PermanentError, TransientError
from core.testing.harness import Conversation
from packs.salon.messages import TEMPLATE_CONFIRMATION, TEMPLATE_REMINDER
from packs.salon.pack import pack
from packs.salon.testing import CalendarEvent, FakeCalendar
from tests.helpers.integration import wa_tenant
from tests.packs.salon.salon_helpers import salon_setup  # noqa: F401 (fixture)
from tests.packs.salon.test_booking import choose
from tests.packs.salon.test_config import configuration
from tests.platform.tenancy.helpers import WA_SECRETS

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]

# Un UUIDv7 con marca de tiempo de enero de 2026: el negocio existía antes de
# cualquier mes que resuma esta verificación.
OLD_ID = UUID(
    int=(int(datetime(2026, 1, 2, tzinfo=UTC).timestamp() * 1000) << 80) | (7 << 76) | (2 << 62)
)


# ── Alta y activación: Calendar y Meta simulados, el resto es la plataforma real ──


def _template_row(spec: Any, status: str) -> dict[str, Any]:
    """Una fila de `message_templates` tal como la devolvería Meta, con los
    `components` que exige el pack (variables y botones en el orden de `spec`)."""
    body = spec.text
    for n in range(1, 10):
        body = body.replace(f"{{{n}}}", f"{{{{{n}}}}}")
    components: list[dict[str, Any]] = [{"type": "BODY", "text": body}]
    if spec.buttons:
        components.append(
            {
                "type": "BUTTONS",
                "buttons": [{"type": "QUICK_REPLY", "text": label} for label in spec.buttons],
            }
        )
    return {
        "name": spec.name,
        "language": spec.language,
        "status": status,
        "components": components,
    }


class MetaFake:
    """Lo que necesita el alta de Meta: la app sigue suscrita, el número está bien y
    las plantillas del pack están, o no, aprobadas con la forma que el pack espera."""

    def __init__(self, app_id: str) -> None:
        self.app_id = app_id
        self.templates_approved = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/subscribed_apps"):
            return httpx.Response(
                200, json={"data": [{"whatsapp_business_api_data": {"id": self.app_id}}]}
            )
        if path.endswith("/message_templates"):
            status = "APPROVED" if self.templates_approved else "PENDING"
            rows = [
                _template_row(TEMPLATE_CONFIRMATION, status),
                _template_row(TEMPLATE_REMINDER, status),
            ]
            return httpx.Response(200, json={"data": rows})
        # El propio número (comprobación de acceso y estado de registro).
        return httpx.Response(
            200,
            json={
                "id": "number",
                "platform_type": "CLOUD_API",
                "status": "CONNECTED",
                "name_status": "APPROVED",
                "quality_rating": "GREEN",
                "messaging_limit_tier": "TIER_1K",
            },
        )


@pytest.fixture
def meta(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], MetaFake]:
    original = httpx.Client

    def install(app_id: str) -> MetaFake:
        fake = MetaFake(app_id)
        monkeypatch.setattr(
            httpx,
            "Client",
            lambda **kwargs: original(transport=httpx.MockTransport(fake.handler), **kwargs),
        )
        return fake

    return install


@pytest.fixture
def calendar(monkeypatch: pytest.MonkeyPatch) -> FakeCalendar:
    cal = FakeCalendar()
    monkeypatch.setattr(context, "CalendarClient", lambda calendar_id, **kwargs: cal)
    return cal


def _inbound(tenant_id: str) -> None:
    InboundEvent.objects.using("owner").create(
        tenant_id=tenant_id,
        id=uuid7(),
        channel="main",
        provider_event_id=str(uuid7()),
        kind="message",
        payload={},
        received_at=timezone.now(),
    )


def test_alta_desde_plantilla_saneada_y_activacion_bloqueada_hasta_calendario_y_plantillas_en_verde(
    monkeypatch: pytest.MonkeyPatch, calendar: FakeCalendar, meta: Callable[[str], MetaFake]
) -> None:
    monkeypatch.setattr("packs.registry.PACKS", {"salon": pack})

    # La plantilla de alta llega con los campos sensibles en blanco (CHG-12.4): nunca se
    # arrastran los valores de la demo a un negocio real.
    blank_fields = forms.template_blank_fields("salon")
    assert blank_fields == ["calendar_id", "contact_phone", "business_name", "info_text"]
    config = forms.pack_template("salon")
    assert config is not None
    for field in blank_fields:
        assert config[field] is None
    config.update(
        calendar_id="cal-real-001@group.calendar.google.com",
        contact_phone="600 111 222",
        business_name="Peluquería Ejemplo",
        info_text="Citas en pleno centro.",
    )

    slug = "salone2e"
    doc = wa_tenant(
        slug,
        pack="salon",
        status="onboarding",
        config=config,
        privacy={"policy_url": "https://example.invalid/privacidad"},
    )
    doc["channel"]["display_phone"] = "+34600000000"
    store.create_tenant(document=doc, secrets=WA_SECRETS, actor="test", comment="Alta")
    _inbound(doc["id"])
    fake = meta(doc["channel"]["app_id"])

    # Las plantillas ya están aprobadas en Meta, pero el calendario está compartido
    # solo en lectura: la activación queda bloqueada únicamente por la salud del canal.
    fake.templates_approved = True
    calendar.fail("check_write_access", PermanentError("solo lectura"), times=2)
    result = activation.checklist(slug)
    assert result.blocking == ["health"]
    with pytest.raises(store.StoreError):
        store.change_status(slug, action="activate", actor="user", confirm_slug=slug)

    # El negocio comparte el calendario con permiso de escritura (el fallo anterior era
    # de un solo intento): con el calendario y las plantillas en verde, se activa.
    result = activation.checklist(slug)
    assert result.blocking == []
    version = store.change_status(slug, action="activate", actor="user", confirm_slug=slug)
    assert isinstance(version, int)


# ── Reserva: paginación bidireccional y horario partido (`[CFG] HORARIO`) ──


def test_reserva_con_paginacion_bidireccional_y_horario_partido(salon: Conversation) -> None:
    salon.config = configuration(slot_step_min=10)
    start = datetime.fromisoformat("2026-03-24T00:00:00+01:00")
    salon.calendar.add(
        CalendarEvent(
            "horario-partido",
            "[CFG] HORARIO 10:00-14:00, 17:00-21:00",
            "",
            start,
            start + timedelta(days=1),
            all_day=True,
        )
    )
    salon.send("hola")
    salon.press("menu_book")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    assert len(salon.state["slots"]) > 7  # hace falta más de una página
    forward = salon.press("hours_page:1")
    forward.expect(list_includes="⬅️ Ver anteriores")
    back = salon.press("hours_page:0")
    back.expect(list_includes="🕒 10:00")  # la misma primera página, de ida o de vuelta
    salon.press("hour_10:00").expect(text_contains="nombre")
    salon.send("Lucía").expect(text_contains="confirmada")
    assert salon.calendar.created[0].start == datetime.fromisoformat("2026-03-24T10:00:00+01:00")


# ── Colisión de horario mientras se confirmaba: recuperación de `SlotTaken` ──


def test_recuperacion_de_un_horario_tomado_mientras_se_confirmaba(salon: Conversation) -> None:
    choose(salon)
    salon.calendar.fail("list_events", TransientError("offline"))
    salon.send("Lucía").expect(text_contains="Estoy confirmando tu cita")
    start = datetime.fromisoformat("2026-03-24T10:00:00+01:00")
    salon.calendar.add(
        CalendarEvent("otra", "Corte - Otra clienta", "", start, start + timedelta(minutes=30))
    )
    turn = salon.resume()
    turn.expect(text_contains="Ese horario ya no está disponible")
    assert len(turn.replies) == 1  # un único interactivo, nunca también «volver al menú»
    assert "hour_10:00" not in str(turn.replies)
    assert not salon.pending
    assert salon.calendar.created == []
    assert salon.notifications == []


# ── Movimiento con timeout de continuación: aviso al dueño con la hora real ──


def test_movimiento_con_timeout_de_continuacion_avisa_al_dueno_con_la_hora_real(
    salon: Conversation,
) -> None:
    choose(salon)
    salon.send("Lucía").expect(text_contains="¡Tu cita está confirmada!")
    salon.send("menú")
    salon.press("menu_move")
    salon.press("move_appt:0")
    salon.press("service_corte")
    salon.press("day_2026-03-24")
    if salon.state["step"] == "BOOK_PERIOD":
        salon.press("period_morning")
    salon.calendar.fail("insert_event", TransientError("offline"), times=50)
    salon.press("hour_11:00")
    for _ in range(len(CONTINUE_WAITS_S) - 1):
        salon.resume()
    salon.resume()
    (notice,) = [n for n in salon.notifications if n.kind == "booking_moved"]
    assert "fecha desconocida" not in notice.text
    assert "11:00" in notice.text and "24 de marzo" in notice.text


# ── Barrido real: cita manual multilínea sin doble aviso en dos pasadas ──


def test_barrido_con_cita_manual_multilinea_sin_doble_aviso_en_dos_pasadas(
    salon_setup: Any,  # noqa: F811 (fixture)
) -> None:
    setup, calendars = salon_setup
    tenant = setup(
        config={
            "reminders_enabled": True,
            "reminder_window_hours": [23, 25],
            "manual_confirmations_enabled": True,
            "manual_confirmations_since": "2026-01-01T00:00:00+01:00",
        }
    )
    now = timezone.now()
    reminder_event = CalendarEvent(
        "manual-24h",
        "Corte - Lucía",
        "Nombre: Lucía García\nTelefono: +34600000001\nNotas: cliente habitual",
        now + timedelta(hours=24),
        now + timedelta(hours=24, minutes=30),
        created=now,
    )
    confirm_event = CalendarEvent(
        "manual-10h",
        "Corte - Marcos",
        "Nombre: Marcos\nTelefono: +34600000002",
        now + timedelta(hours=10),
        now + timedelta(hours=10, minutes=30),
        created=now,
    )
    calendars.main.add(reminder_event)
    calendars.main.add(confirm_event)
    # Dos pasadas consecutivas, como haría el periódico cada 15 minutos.
    periodic.run_periodic(tenant.id, "calendar_sweep", int(now.timestamp()))
    periodic.run_periodic(tenant.id, "calendar_sweep", int(now.timestamp()))
    messages = list(OutboundMessage.objects.using("owner").filter(tenant_id=tenant.id))
    assert len(messages) == 2  # ni la cita de 24h ni la de 10h se avisan dos veces
    idem_keys = {m.idem_key for m in messages}
    assert any(k.startswith(f"reminder:{reminder_event.gcal_id}:") for k in idem_keys)
    assert any(k.startswith(f"confirm:{confirm_event.gcal_id}") for k in idem_keys)


# ── Resumen mensual: el cambio de mes se decide en la hora local, no en UTC ──


def test_resumen_mensual_usa_el_cambio_de_dia_local_no_utc(
    salon_setup: Any,  # noqa: F811 (fixture)
) -> None:
    setup, calendars = salon_setup
    tenant = setup(id=str(OLD_ID), owner={"summary_monthly": True})
    OwnerLink.objects.create(tenant_id=tenant.id, chat_id=555, linked_at=timezone.now())

    # A las 23:50 del 31/10 hora local (Europe/Madrid, UTC+1): sigue siendo octubre.
    inside = datetime.fromisoformat("2026-10-31T23:50:00+01:00")
    calendars.main.add(
        CalendarEvent(
            "dentro-de-octubre",
            "Corte - Dentro",
            "",
            inside,
            inside + timedelta(minutes=30),
            private={"fp_key": "k", "fp_service": "corte"},
        )
    )
    # A las 00:10 del 01/11 hora local: ya es noviembre, aunque en UTC sea todavía
    # las 23:10 del 31/10 (la misma tarde que el evento anterior).
    outside = datetime.fromisoformat("2026-11-01T00:10:00+01:00")
    calendars.main.add(
        CalendarEvent(
            "fuera-de-octubre",
            "Corte - Fuera",
            "",
            outside,
            outside + timedelta(minutes=30),
            private={"fp_key": "k", "fp_service": "corte"},
        )
    )

    now = datetime.fromisoformat("2026-11-01T13:00:00+01:00").astimezone(UTC)
    assert summary.dispatch_owner_summaries(now) == 1
    summary.send_owner_summary(tenant.id, 2026, 10)
    (notification,) = Notification.objects.using("owner").filter(kind=summary.OWNER_SUMMARY_KIND)
    assert "Citas: 1" in notification.text  # solo la cita del 31/10 cuenta en octubre
