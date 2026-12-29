"""Pack contract."""

import logging
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from core.actions import Action
from core.clock import Clock
from core.effects import EffectJournal
from core.idem import IdemKeys
from core.messages import IncomingMessage
from core.proactive import TemplateSpec
from core.replies import Reply


@dataclass(frozen=True)
class TenantInfo:
    id: UUID
    slug: str
    name: str
    timezone: ZoneInfo
    # Privacy link of the first-contact notice (the tenant document's `privacy`); None →
    # the notice only names the business.
    policy_url: str | None = None


@dataclass(frozen=True)
class ContactInfo:
    id: UUID
    external_id: str
    phone: str | None
    display_name: str | None
    alias_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class HealthIssue:
    code: str
    message: str
    severity: str = "🟡"


@dataclass(frozen=True)
class SummaryLine:
    """One line of the owner's summary, contributed by the pack (ADR-007)."""

    icon: str  # one emoji
    label: str
    value: Decimal
    unit: Literal["count", "eur"] = "count"
    note: str | None = None  # shown in brackets after the value


# ctx has contact=None and no calendar lock; [start, end) is the reported period, aware
# in the tenant's own timezone; recorded are the tenant's MetricEvent totals by kind in
# that period. Runs without an open transaction: the pack may call Calendar.
type SummaryHook = Callable[
    [PackContext, datetime, datetime, Mapping[str, Decimal]], list[SummaryLine]
]


@dataclass(frozen=True)
class PackContext:
    tenant: TenantInfo
    config: BaseModel  # the pack's validated config
    data: object | None  # what load_data returned
    contact: ContactInfo | None  # None in periodic handlers
    state: Mapping[str, Any]  # current state (read-only)
    clock: Clock
    # Only if the pack needs_calendar, already bound to the channel's calendar. Its
    # Protocol lives in the pack (packs/salon/ports.py), which core cannot import.
    calendar: Any
    lock: Callable[[str], AbstractContextManager[None]]  # key prefixed with tenant and calendar
    idem: IdemKeys
    log: logging.Logger | logging.LoggerAdapter[logging.Logger]
    # Communication capability, without exposing which channel the pack runs on.
    can_contact_by_phone: bool = False
    effects: EffectJournal | None = None
    # True when a `TransientError` of this run will not be retried by the job: the pack may
    # answer `ContinueLater` instead of letting it escape (ADR-033).
    last_attempt: bool = False
    # 0 in the run of the message itself; n >= 1 in the n-th run `ContinueLater` asked for.
    followup: int = 0


@dataclass
class PackResult:
    replies: list[Reply] = field(default_factory=list)
    state: dict[str, Any] | None = None  # None = unchanged; {} = reset
    actions: list[Action] = field(default_factory=list)
    # True when the last reply is the pack's main menu: the platform adds the privacy
    # line below it (`core.conversation.with_notice`), every time, not only the first.
    menu: bool = False


@dataclass(frozen=True)
class OwnerNotice:
    """One kind of `NotifyOwner` a pack can emit, with the label the panel
    shows next to its checkbox in `owner.notify`."""

    kind: str
    label: str


@dataclass(frozen=True)
class Periodic:
    name: str
    every_min: int
    handler: Callable[[PackContext], list[Action]]  # ctx has contact=None and state={}
    max_delay_min: int = 60


@dataclass(frozen=True)
class Continuation:
    """What a pack that answers `ContinueLater` says in the two moments only it can word
    (ADR-033). Both receive a context with no usable calendar calls expected and the
    message the pending operation started with; neither may call outside services."""

    # The contact writes (anything, `menú` and an old button too) while the operation is
    # still pending: the replies (state and actions are ignored).
    busy: Callable[[PackContext, IncomingMessage], PackResult]
    # The window ended without an answer. `ctx.state` is the state the operation started
    # from; the result's replies, state and actions are applied once.
    expired: Callable[[PackContext, IncomingMessage], PackResult]


@dataclass(frozen=True)
class OwnerActionOption:
    """Opción elegible en un paso `objetivo` (ADR-035): el id que el pack recibe
    sin cambios si el dueño la elige, y el título que ve — ya acotado a los
    límites comunes de los dos canales (`core.limits`), porque la plataforma
    nunca interpreta ni retoca lo que el pack decide mostrar aquí."""

    id: str
    title: str


@dataclass(frozen=True)
class OwnerActionTargetStep:
    """Paso `objetivo`: el dueño elige una opción de la lista que `options`
    resuelve para el `PackContext` dado (p. ej. los pueblos servidos de
    `bus`). La plataforma nunca sabe qué representa el id elegido."""

    label: str
    options: Callable[[PackContext], list[OwnerActionOption]]


@dataclass(frozen=True)
class OwnerActionDateStep:
    """Paso `fecha`: el dueño escribe una fecha. El motor de diálogo la valida
    en formato, que no sea pasada (C-02) y, si el pack declara `valid_range`,
    dentro de ese rango, y que `reject` no la rechace; nunca llega al pack como
    texto libre sin validar."""

    label: str
    # Rango (inicio, fin) inclusive en el que la fecha es válida para este
    # negocio, o `None` si no hay límite (p. ej. la vigencia del calendario
    # de `bus`). Por defecto ningún pack está obligado a declararlo.
    valid_range: Callable[[PackContext], tuple[date, date] | None] | None = None
    # Motivo legible por el que la acción no aplica a esa fecha (ya dentro del
    # rango), o `None` si vale: el bot lo muestra y vuelve a pedir la fecha.
    reject: Callable[[PackContext, date], str | None] | None = None


@dataclass(frozen=True)
class OwnerActionTextStep:
    """Paso `texto_corto`: el dueño escribe un texto libre corto (p. ej. el
    motivo de una anulación), acotado a `max_length` caracteres (C-01); el
    motor lo acota, nunca lo interpreta."""

    label: str
    max_length: int


@dataclass(frozen=True)
class OwnerActionAnswers:
    """Lo que el dueño ha contestado a los pasos de una acción, ya validado por
    el motor de diálogo: el id elegido en `objetivo`, la fecha de `fecha` y el
    texto de `texto_corto` — `None` en el que la acción no declara."""

    target: str | None = None
    date: date | None = None
    text: str | None = None


@dataclass(frozen=True)
class OwnerActionConfirmStep:
    """Paso `confirmar`: el dueño confirma antes de que se aplique la acción."""

    label: str
    # Líneas extra a mostrar en el resumen de confirmación, antes de `label`
    # (p. ej. las líneas de autobús afectadas); `None` si no hace falta.
    details: Callable[[PackContext, OwnerActionAnswers], list[str]] | None = None


type OwnerActionStep = (
    OwnerActionTargetStep | OwnerActionDateStep | OwnerActionTextStep | OwnerActionConfirmStep
)


@dataclass(frozen=True)
class OwnerActionWrite:
    """Lo que escribir para aplicar una acción acotada (ADR-035): el dataset
    del pack al que pertenece (como lo nombra `load_data`), la ruta dentro de
    ese dataset y el texto ya en su formato. El id que `path` contiene es
    determinista a partir de lo contestado — nunca aleatorio: lo necesita la
    idempotencia de un reintento del webhook (AC-08)."""

    dataset: str
    path: str
    content: str


class OwnerActionError(Exception):
    """`apply` no puede aplicar la acción con lo que el dueño ha contestado; el
    mensaje es el motivo legible que el bot le devuelve, nunca una adivinanza
    silenciosa (regla del bot)."""


# Se llama tras el paso `confirmar`, con lo contestado en los pasos anteriores.
type OwnerActionApply = Callable[[PackContext, OwnerActionAnswers], OwnerActionWrite]


@dataclass(frozen=True)
class OwnerAction:
    """Una acción acotada que el catálogo del pack ofrece al dueño desde su
    bot, sin pasar por el operador (ADR-035): id estable, título visible y
    los pasos que pide, en ese orden (el último siempre `confirmar`)."""

    id: str
    title: str
    steps: tuple[OwnerActionStep, ...]
    apply: OwnerActionApply


@dataclass(frozen=True, kw_only=True)
class Pack:
    name: str
    config_schema: type[BaseModel]
    state_version: int
    conversation_timeout_min: int = 30
    handle_message: Callable[[PackContext, IncomingMessage], PackResult]
    periodic: list[Periodic] = field(default_factory=list)
    needs_calendar: bool = False
    load_data: Callable[[TenantInfo, BaseModel, Path], object] | None = None
    dataset_summary: Callable[[str, Path], dict[str, Any]] | None = None
    """Validates a dataset on its own (no tenant config) and returns a small,
    JSON-serializable summary of it — e.g. `bus`'s towns and lines (ADR-013). `path`
    is the dataset's own directory (what `load_data` sees under
    `datasets/<name>/`), never a whole tenant's. Raises on invalid data."""
    health: Callable[[PackContext], list[HealthIssue]] | None = None
    templates: list[TemplateSpec] = field(default_factory=list)
    required_templates: Callable[[BaseModel], list[TemplateSpec]] | None = None
    """Which of `templates` this tenant's config actually needs (AC-01); called through
    `templates_for`, never directly. A pack without this hook needs every template it
    declares, same as a config this pack cannot read (`templates_for(None)`)."""
    summary: SummaryHook | None = None
    owner_notices: tuple[OwnerNotice, ...] = ()
    """Kinds of `NotifyOwner` this pack can emit. A new tenant's `owner.notify`
    starts with all of them, same as the demo; the operator unchecks what it does
    not want."""
    template: Path | None = None
    """Directory containing the initial demo document and optional datasets."""
    template_blank: tuple[str, ...] = ()
    """Config fields cleared when the template initializes a new business."""
    continuation: Continuation | None = None
    """Required when the pack answers `ContinueLater`."""
    test_calendar: Callable[[], object] | None = None
    """When `needs_calendar`: builds an in-memory double for `manage.py chat`.
    Never used outside that dev tool; the real calendar is wired by the worker."""
    owner_actions: tuple[OwnerAction, ...] = ()
    """Catálogo de acciones acotadas que el dueño del negocio puede pedir
    desde su bot, sin pasar por el operador (ADR-035). Vacío por defecto: un
    pack que no lo declara (como `salon` hoy) no muestra ninguna."""

    def templates_for(self, config: BaseModel | None) -> list[TemplateSpec]:
        """The templates this tenant actually needs, given its validated `config`
        (AC-01): every one of `templates` without `required_templates`, or without a
        config to ask (a degraded tenant passes `None`)."""
        if self.required_templates is None or config is None:
            return list(self.templates)
        return self.required_templates(config)
