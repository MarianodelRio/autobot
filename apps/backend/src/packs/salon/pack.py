"""Salon pack declaration: booking, management and per-calendar sweep."""

from pathlib import Path
from typing import Any

from pydantic import BaseModel

from core.pack import Continuation, OwnerNotice, Pack, Periodic
from core.proactive import TemplateSpec
from packs.salon import continuation, health, summary, sweep
from packs.salon.config import SalonConfig
from packs.salon.conversation import handle
from packs.salon.messages import TEMPLATE_CONFIRMATION, TEMPLATE_REMINDER

OWNER_NOTICES = (
    OwnerNotice("booking_created", "Cita nueva"),
    OwnerNotice("booking_cancelled", "Cita cancelada"),
    OwnerNotice("booking_moved", "Cita movida"),
    OwnerNotice("move_cancel_failed", "No se pudo cancelar al mover una cita"),
)


def _test_calendar() -> Any:
    # Deferred: this import only happens when `manage.py chat` actually calls it, so
    # packs/salon/pack.py (always imported via the registry) never pulls in its own
    # test double just by being registered.
    from packs.salon.testing import FakeCalendar

    return FakeCalendar()


def required_templates(config: BaseModel) -> list[TemplateSpec]:
    """Only the proactive messages this business's switches actually send (AC-01)."""
    assert isinstance(config, SalonConfig)
    templates = []
    if config.manual_confirmations_enabled:
        templates.append(TEMPLATE_CONFIRMATION)
    if config.reminders_enabled:
        templates.append(TEMPLATE_REMINDER)
    return templates


pack = Pack(
    template=Path(__file__).parent / "template",
    template_blank=("calendar_id", "contact_phone", "business_name", "info_text"),
    name="salon",
    config_schema=SalonConfig,
    state_version=1,
    handle_message=handle,
    needs_calendar=True,
    periodic=[Periodic("calendar_sweep", every_min=15, handler=sweep.run, max_delay_min=60)],
    health=health.check,
    templates=[TEMPLATE_CONFIRMATION, TEMPLATE_REMINDER],
    required_templates=required_templates,
    summary=summary.summarize,
    owner_notices=OWNER_NOTICES,
    continuation=Continuation(busy=continuation.busy, expired=continuation.expired),
    test_calendar=_test_calendar,
)
