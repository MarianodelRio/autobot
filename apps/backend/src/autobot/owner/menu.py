"""The notify bot's menu: declarative lists, so a future option is one entry. `MENU`
holds the owner's options (ADR-007: "Cómo va el mes", "Contacto", "Mi enlace") and
`operator.OPERATOR_MENU` the operator's (ADR-029); a chat sees the operator's ones if it
is the operator's chat, then the owner's ones if it is connected to a business."""

from dataclasses import dataclass
from datetime import datetime

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from autobot.owner import requests, texts
from autobot.owner.invites import InviteError, create_invite_link
from autobot.owner.links import OWNER_INVITE_HOURS
from autobot.owner.operator import OPERATOR_MENU
from autobot.owner.options import MenuOption, OwnerChat
from autobot.runtime import summary
from autobot.runtime.context import build_context
from autobot.runtime.models import Channel, OwnerChangeRequest, OwnerEvent
from autobot.tenancy.models import OwnerBoundedChange
from autobot.tenancy.registry import LoadedTenant
from core.limits import (
    MAX_BUTTON_TITLE,
    MAX_BUTTONS,
    MAX_ID_BYTES,
    MAX_INTERACTIVE_BODY,
    MAX_LIST_ROWS,
    MAX_ROW_DESCRIPTION,
    MAX_ROW_TITLE,
    MAX_TEXT,
    cut_utf16,
    utf16_len,
)
from core.pack import OwnerActionTargetStep
from core.replies import Buttons, List, Reply, Text
from core.serialization import dump_outbound, load_outbound
from core.ui import button, buttons_msg, list_msg, row, section

__all__ = [
    "ACTION_PREFIX",
    "CHANGES_OPTION",
    "CHANGES_PAYLOAD",
    "MENU",
    "REVERT_PREFIX",
    "MenuOption",
    "MenuOutcome",
    "OwnerChat",
    "action_options",
    "action_payload",
    "action_tenants",
    "answer",
    "cached_outcome",
    "handle",
    "menu_replies",
    "options",
    "parse_action_payload",
    "parse_revert_payload",
    "revert_payload",
]

ACTION_PREFIX = "act:"
CHANGES_PAYLOAD = "owner:changes"
REVERT_PREFIX = "owner:rev:"
MENU_REPLIES_KEY = "autobot_menu_replies"


@dataclass(frozen=True)
class MenuOutcome:
    replies: list[Reply]
    slug: str | None = None


def revert_payload(change_id: int) -> str:
    """Payload de fila para solicitar la reversión de un cambio acotado."""
    return f"{REVERT_PREFIX}{change_id}"


def parse_revert_payload(payload: str) -> int | None:
    """Extrae el id entero positivo de `owner:rev:<id>`, o None si no encaja."""
    if not payload.startswith(REVERT_PREFIX):
        return None
    raw = payload[len(REVERT_PREFIX) :]
    if not raw.isdigit():
        return None
    value = int(raw)
    return value if value > 0 else None


def action_payload(pack_name: str, action_id: str) -> str:
    """Payload de botón/fila para iniciar una acción acotada desde el menú."""
    return f"{ACTION_PREFIX}{pack_name}:{action_id}"


def parse_action_payload(payload: str) -> tuple[str, str] | None:
    """Extrae `(pack_name, action_id)` de un payload `act:<pack>:<action_id>`, o None."""
    if not payload.startswith(ACTION_PREFIX):
        return None
    pack_name, sep, action_id = payload[len(ACTION_PREFIX) :].partition(":")
    if not sep or not pack_name or not action_id:
        return None
    return pack_name, action_id


def action_tenants(chat: OwnerChat) -> list[LoadedTenant]:
    """Negocios del chat en los que se pueden ejecutar acciones acotadas: usables, no
    degradados y con pack y config cargados, ordenados por nombre."""
    return [
        t
        for t in sorted(chat.tenants, key=lambda t: t.info.name)
        if _usable(t) and not t.is_degraded and t.pack is not None and t.config is not None
    ]


def action_options(chat: OwnerChat) -> list[MenuOption]:
    """Acciones del catálogo `Pack.owner_actions` de los negocios del chat, deduplicadas
    por `(pack, action_id)` para no repetir entradas en chats multi-negocio."""
    seen: set[tuple[str, str]] = set()
    result: list[MenuOption] = []
    for tenant in action_tenants(chat):
        assert tenant.pack is not None
        for action in tenant.pack.owner_actions:
            key = (tenant.pack.name, action.id)
            if key in seen:
                continue
            seen.add(key)
            payload = action_payload(tenant.pack.name, action.id)
            if len(payload.encode()) > MAX_ID_BYTES:
                continue
            result.append(
                MenuOption(
                    id=payload,
                    title=cut_utf16(action.title, MAX_ROW_TITLE),
                    answer=lambda _chat: "",
                )
            )
    return result


def status_text(chat: OwnerChat) -> str:
    return _status_text(chat, timezone.now())


def _status_text(chat: OwnerChat, now: datetime) -> str:
    sections: list[str] = []
    any_eur = False
    head = None
    for tenant in sorted(chat.tenants, key=lambda t: t.info.name):
        start, end = summary.month_to_date(now, tenant.info.timezone)
        if head is None:
            head = summary.header(start, end, monthly=False)
        if not _usable(tenant):
            sections.append(f"{tenant.info.name}\n\n{texts.not_active(tenant)}")
            continue
        block = summary.build_summary(tenant, start, end)
        if block.pack_failed:
            sections.append(f"{tenant.info.name}\n\n{texts.PACK_FAILED}")
            continue
        sections.append(f"{tenant.info.name}\n\n" + "\n".join(summary.block_lines(block)))
        any_eur = any_eur or any(line.unit == "eur" for line in block.pack_lines)
    assert head is not None  # chat.tenants is never empty when this is called
    text = head + "\n" + "\n\n".join(sections)
    if any_eur:
        text += "\n\n" + summary.note(monthly=False)
    return text


def _usable(tenant: LoadedTenant) -> bool:
    """ADR-007: a demo tenant answers even `paused`; a real
    tenant must be `active` and not degraded."""
    if tenant.is_demo:
        return True
    return tenant.document.status == "active" and not tenant.is_degraded


def reconnect_text(chat: OwnerChat) -> str:
    """A fresh invite link per tenant of this chat, so the owner can connect
    a replacement device themselves without asking the operator. Reuses the same
    `create_invite_link` the panel's «Invitar al dueño» and `owner_invite` use."""

    lines = []
    for tenant in sorted(chat.tenants, key=lambda t: t.info.name):
        try:
            invite = create_invite_link(tenant)
        except InviteError:
            lines.append(texts.reconnect_failed(tenant))
            continue
        lines.append(
            texts.reconnect_line(
                tenant,
                invite.url,
                hours=OWNER_INVITE_HOURS,
                replaces_chat=invite.replaces_chat,
            )
        )
    return "🔗 Enlace para conectar otro dispositivo:\n\n" + "\n\n".join(lines)


MENU: list[MenuOption] = [
    MenuOption("owner:status", "📊 Cómo va el mes", status_text),
    MenuOption(
        "owner:contact",
        "✉️ Contacto",
        lambda chat: texts.contact(),
        available=lambda chat: bool(settings.OWNER_SUPPORT_EMAIL),
    ),
    MenuOption("owner:reconnect", "🔗 Mi enlace", reconnect_text),
]


CHANGES_OPTION = MenuOption(CHANGES_PAYLOAD, "📋 Mis cambios", lambda _chat: "")


def options(chat: OwnerChat) -> list[MenuOption]:
    """The options this chat sees: the operator's first (only in the operator's chat),
    then the owner's (only with a business connected), followed by the bounded actions
    of their packs and «Mis cambios» when at least one pack declares bounded actions."""
    actions = action_options(chat) if chat.tenants else []
    groups = (
        (OPERATOR_MENU, chat.operator),
        (MENU, bool(chat.tenants)),
        (actions, bool(actions)),
        ([CHANGES_OPTION], bool(actions)),
    )
    return [o for group, shown in groups if shown for o in group if o.available(chat)]


def _chunk_reply(body: str, chunk: list[MenuOption]) -> Reply:
    # Un título que no cabe en un botón va en lista: ahí no se corta.
    if len(chunk) <= MAX_BUTTONS and all(utf16_len(o.title) <= MAX_BUTTON_TITLE for o in chunk):
        return buttons_msg(body, [button(o.id, o.title) for o in chunk])
    rows = [row(o.id, o.title) for o in chunk]
    return list_msg(body, "Ver opciones", [section(None, rows)])


def menu_replies(chat: OwnerChat, body: str) -> list[Reply]:
    """The answer and the menu. Answers that outgrow an interactive body (1.024
    characters) go as a text of their own (up to 4.096) and the menu after it; if
    the menu itself exceeds `MAX_LIST_ROWS` (10), it splits into blocks that fit."""
    available = options(chat)
    replies: list[Reply] = []
    menu_body = body
    if len(body) > MAX_INTERACTIVE_BODY:
        replies.append(Text(body))
        menu_body = texts.MORE
    if not available:
        return replies or [Text(menu_body)]
    chunks = [available[i : i + MAX_LIST_ROWS] for i in range(0, len(available), MAX_LIST_ROWS)]
    replies.append(_chunk_reply(menu_body, chunks[0]))
    for extra in chunks[1:]:
        replies.append(_chunk_reply(texts.MORE, extra))
    return replies


def answer(chat: OwnerChat, payload: str) -> str | None:
    """The text of the option `payload` names, or `None` if it does not match any
    static option this chat sees."""
    if (
        payload.startswith(ACTION_PREFIX)
        or payload == CHANGES_PAYLOAD
        or payload.startswith(REVERT_PREFIX)
    ):
        return None
    for option in options(chat):
        if option.id == payload:
            return option.answer(chat)
    return None


def cached_outcome(event: OwnerEvent) -> MenuOutcome | None:
    """Si este evento ya encoló una reversión de menú y guardó sus respuestas para
    proteger un reintento de entrega, las devuelve sin volver a encolar."""
    if not isinstance(event.payload, dict):
        return None
    marker = event.payload.get(MENU_REPLIES_KEY)
    if not isinstance(marker, dict):
        return None
    raw_replies = marker.get("replies")
    if not isinstance(raw_replies, list) or not raw_replies:
        return None
    replies: list[Reply] = []
    for raw in raw_replies:
        loaded = load_outbound(raw)
        if isinstance(loaded, (Text, Buttons, List)):
            replies.append(loaded)
    if not replies:
        return None
    slug = marker.get("slug")
    return MenuOutcome(replies=replies, slug=slug if isinstance(slug, str) else None)


def handle(
    chat: OwnerChat,
    payload: str,
    *,
    event: OwnerEvent | None = None,
    now: datetime | None = None,
) -> MenuOutcome | None:
    """Atiende opciones de menú con respuesta interactiva propia («Mis cambios» y
    revertir un cambio acotado). Nunca abre la conexión `"owner"` (C-05)."""
    current_time = now or timezone.now()
    if payload == CHANGES_PAYLOAD:
        if not action_options(chat):
            return None
        return _list_changes(chat, now=current_time)
    change_id = parse_revert_payload(payload)
    if change_id is not None:
        return _revert_change(chat, change_id, event=event, now=current_time)
    return None


def _action_title(tenant: LoadedTenant, action_id: str) -> str:
    if tenant.pack is not None:
        for action in tenant.pack.owner_actions:
            if action.id == action_id:
                return action.title
    return action_id


def _target_title(tenant: LoadedTenant, action_id: str, target_id: str) -> str:
    """El nombre legible de `target_id` (p. ej. el pueblo), buscándolo entre las
    opciones del primer paso `objetivo` de la acción (mismo patrón que
    `dialog._resolve_options`); conserva el id como respaldo si no aparece —
    la plataforma nunca sabe qué representa (ADR-035)."""
    if tenant.pack is None:
        return target_id
    for action in tenant.pack.owner_actions:
        if action.id != action_id:
            continue
        for step in action.steps:
            if not isinstance(step, OwnerActionTargetStep):
                continue
            ctx = build_context(tenant, Channel.MAIN, contact=None, state={}, event_id=None)
            for opt in step.options(ctx):
                if opt.id == target_id:
                    return opt.title
            break
        break
    return target_id


def _list_changes(chat: OwnerChat, *, now: datetime) -> MenuOutcome:
    tenants = action_tenants(chat)
    by_id = {t.id: t for t in tenants}
    slug = tenants[0].slug if len(tenants) == 1 else None
    if not by_id:
        return MenuOutcome(
            menu_replies(chat, "ℹ️ No tienes cambios activos ahora mismo."), slug=slug
        )

    today_by_tenant = {t.id: now.astimezone(t.info.timezone).date() for t in tenants}
    min_today = min(today_by_tenant.values())
    rows = (
        OwnerBoundedChange.objects.using("default")
        .filter(tenant_id__in=by_id, reverted_at__isnull=True, date__gte=min_today)
        .order_by("date", "id")
    )
    active = [c for c in rows if c.date >= today_by_tenant[c.tenant_id]]
    if not active:
        return MenuOutcome(
            menu_replies(chat, "ℹ️ No tienes cambios activos ahora mismo."), slug=slug
        )

    has_more = len(active) > MAX_LIST_ROWS
    shown = active[:MAX_LIST_ROWS]
    multi = len(tenants) > 1

    lines = ["📋 *Tus cambios activos*"]
    list_rows = []
    for change in shown:
        tenant = by_id[change.tenant_id]
        title_action = _action_title(tenant, change.action)
        target_title = _target_title(tenant, change.action, change.target)
        fecha_str = change.date.strftime("%d/%m/%Y")
        prefix = f"[{tenant.info.name}] " if multi else ""
        reason_part = f" — {change.reason}" if change.reason else ""
        target_part = f" ({target_title})" if target_title else ""
        lines.append(f"• {prefix}{fecha_str} · {title_action}{target_part}{reason_part}")

        # Sin objetivo, la fila lleva la fecha completa; la acción va en la descripción.
        row_title = (
            cut_utf16(f"↩️ {change.date:%d/%m} · {target_title}", MAX_ROW_TITLE)
            if target_title
            else f"↩️ {fecha_str}"
        )
        desc = f"{tenant.info.name}: {title_action}" if multi else title_action
        if change.reason:
            desc = f"{desc} — {change.reason}"
        list_rows.append(
            row(revert_payload(change.id), row_title, cut_utf16(desc, MAX_ROW_DESCRIPTION))
        )

    prompt = (
        f"Mostrando los {MAX_LIST_ROWS} primeros. Pulsa uno para revertirlo."
        if has_more
        else "Pulsa un cambio para revertirlo."
    )
    body = "\n".join(lines) + f"\n\n{prompt}"
    if len(body) > MAX_INTERACTIVE_BODY:
        replies: list[Reply] = [
            Text(body[:MAX_TEXT]),
            list_msg(prompt, "Revertir cambio", [section(None, list_rows)]),
        ]
    else:
        replies = [list_msg(body, "Revertir cambio", [section(None, list_rows)])]
    return MenuOutcome(replies, slug=slug)


def _revert_change(
    chat: OwnerChat,
    change_id: int,
    *,
    event: OwnerEvent | None,
    now: datetime,
) -> MenuOutcome:
    tenants = action_tenants(chat)
    by_id = {t.id: t for t in tenants}
    change = (
        OwnerBoundedChange.objects.using("default")
        .filter(pk=change_id, tenant_id__in=by_id)
        .first()
    )
    if change is None:
        outcome = MenuOutcome(
            menu_replies(chat, "⚠️ Ese cambio no existe o no pertenece a tu negocio.")
        )
        _cache_only(event, outcome)
        return outcome

    tenant = by_id[change.tenant_id]
    if change.reverted_at is not None:
        outcome = MenuOutcome(
            menu_replies(chat, "ℹ️ Ese cambio ya estaba revertido."), slug=tenant.slug
        )
        _cache_only(event, outcome)
        return outcome

    today = now.astimezone(tenant.info.timezone).date()
    if change.date < today:
        outcome = MenuOutcome(
            menu_replies(chat, "ℹ️ Ese cambio ya pasó y no se puede revertir."), slug=tenant.slug
        )
        _cache_only(event, outcome)
        return outcome

    already_pending = (
        OwnerChangeRequest.objects.using("default")
        .filter(
            tenant_id=tenant.id,
            kind=OwnerChangeRequest.Kind.REVERT,
            bounded_change_id=change.id,
            status=OwnerChangeRequest.Status.PENDING,
        )
        .exists()
    )
    if already_pending:
        outcome = MenuOutcome(
            menu_replies(chat, "ℹ️ La reversión de ese cambio ya está en curso."), slug=tenant.slug
        )
        _cache_only(event, outcome)
        return outcome

    fecha_str = change.date.strftime("%d/%m/%Y")
    target_title = _target_title(tenant, change.action, change.target)
    outcome = MenuOutcome(
        menu_replies(
            chat,
            f"✅ Reversión registrada ({fecha_str} · "
            f"{target_title or _action_title(tenant, change.action)}). "
            "Se aplicará en unos segundos.",
        ),
        slug=tenant.slug,
    )
    with transaction.atomic(using="default"):
        requests.enqueue_revert(tenant.id, change.id)
        _save_cached_replies(event, outcome)
    return outcome


def _save_cached_replies(event: OwnerEvent | None, outcome: MenuOutcome) -> None:
    if event is None or not isinstance(event.payload, dict):
        return
    OwnerEvent.objects.filter(id=event.id).update(
        payload={
            **event.payload,
            MENU_REPLIES_KEY: {
                "replies": [dump_outbound(r) for r in outcome.replies],
                "slug": outcome.slug,
            },
        }
    )


def _cache_only(event: OwnerEvent | None, outcome: MenuOutcome) -> None:
    if event is None:
        return
    with transaction.atomic(using="default"):
        _save_cached_replies(event, outcome)
