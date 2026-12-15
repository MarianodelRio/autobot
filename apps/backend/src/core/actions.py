"""What a pack wants to happen besides replying."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from core.proactive import TemplateSpec


@dataclass(frozen=True)
class ContactRef:
    """An existing contact, or a phone with no contact yet (manual bookings)."""

    contact_id: UUID | None = None
    phone: str | None = None

    def __post_init__(self) -> None:
        if (self.contact_id is None) == (self.phone is None):
            raise ValueError("ContactRef needs exactly one of contact_id or phone")


@dataclass(frozen=True)
class SendProactive:
    to: ContactRef
    template: TemplateSpec
    params: list[str]
    button_payloads: list[str]
    idem_key: str
    # Latest moment at which the message is still useful (a reminder after the appointment
    # has started is not); an aware datetime. The platform stops retrying at the earlier of
    # this and its own 24 h limit (ADR-024).
    not_after: datetime | None = None


@dataclass(frozen=True)
class NotifyOwner:
    kind: str
    text: str
    idem_key: str


@dataclass(frozen=True)
class UpdateContact:
    display_name: str | None = None


@dataclass(frozen=True)
class RecordMetric:
    """A business event for the owner's periodic summary (`autobot.runtime.summary`)."""

    kind: str
    idem_key: str
    value: Decimal = Decimal(1)


@dataclass(frozen=True)
class ContinueLater:
    """The pack started something outside the platform and does not know how it ended
    (a booking whose answer was lost). The platform answers with the replies of the result,
    keeps the conversation busy and, a little later and as many times as its window allows,
    runs the same message again with the same event id, so the idempotency keys of the first
    run still hold (ADR-033). Only for work that is safe to repeat: the pack must recognise
    on its own what a previous run already did."""


type Action = SendProactive | NotifyOwner | UpdateContact | RecordMetric | ContinueLater
