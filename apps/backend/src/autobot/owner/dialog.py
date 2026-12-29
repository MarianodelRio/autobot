"""Motor de diálogo guiado con estado para el bot de dueños (CHG-7, ADR-035).

Genérico sobre los tipos de paso declarados en `core.pack` (`OwnerActionTargetStep`,
`OwnerActionDateStep`, `OwnerActionTextStep`, `OwnerActionConfirmStep`): no conoce
ningún pack ni importa `packs.*`, `autobot.owner.actions` ni `autobot.tenancy.store`,
ni abre nunca la conexión `"owner"` (C-05). Al confirmar, escribe una
`OwnerChangeRequest` como `fp_app` y encola solo su id en `owner_changes` mediante
`autobot.owner.requests.enqueue_apply`, respondiendo fuera de cualquier transacción
(C-04)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any

from django.db import transaction
from django.utils import timezone

from autobot.owner import menu, requests
from autobot.owner.options import OwnerChat
from autobot.runtime.context import build_context
from autobot.runtime.models import Channel, OwnerDialogState, OwnerEvent
from autobot.tenancy.registry import LoadedTenant
from core.limits import MAX_ID_BYTES, MAX_INTERACTIVE_BODY, MAX_LIST_ROWS, MAX_ROW_TITLE, cut_utf16
from core.messages import IncomingMessage
from core.pack import (
    OwnerAction,
    OwnerActionAnswers,
    OwnerActionConfirmStep,
    OwnerActionDateStep,
    OwnerActionError,
    OwnerActionOption,
    OwnerActionTargetStep,
    OwnerActionTextStep,
    PackContext,
)
from core.replies import Buttons, List, Reply, Text
from core.serialization import dump_outbound, load_outbound
from core.ui import button, buttons_msg, list_msg, row, section

log = logging.getLogger(__name__)

DIALOG_TTL = timedelta(minutes=20)
DIALOG_PREFIX = "dlg:"
TENANT_PREFIX = "dlg:t:"
OPTION_PREFIX = "dlg:o:"
PAGE_PREFIX = "dlg:p:"
CONFIRM_PAYLOAD = "dlg:ok"
CANCEL_PAYLOAD = "dlg:cancel"
CANCEL_WORDS = frozenset({"cancelar", "/cancel", "/cancelar"})

# Clave en `OwnerEvent.payload` que guarda las respuestas ya calculadas para este evento
# dentro de la misma transacción que avanza `OwnerDialogState` o encola
# `OwnerChangeRequest`: si Telegram devuelve `RetryLater`, el reintento reenvía esas
# mismas respuestas sin avanzar el diálogo ni encolar por segunda vez.
DIALOG_REPLIES_KEY = "autobot_dialog_replies"

_DMY_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_MAX_SPECIAL_ID = 64


@dataclass(frozen=True)
class DialogOutcome:
    replies: list[Reply]
    slug: str | None = None


def clear(chat_id: int) -> None:
    """Borra cualquier diálogo abierto del chat (p. ej. al vincular con `/start`)."""
    OwnerDialogState.objects.filter(chat_id=chat_id).delete()


def cached_outcome(event: OwnerEvent) -> DialogOutcome | None:
    """Si este evento ya aplicó su transición de diálogo y guardó sus respuestas para
    proteger un reintento de entrega, las devuelve sin tocar estado ni colas."""
    if not isinstance(event.payload, dict):
        return None
    marker = event.payload.get(DIALOG_REPLIES_KEY)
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
    return DialogOutcome(replies=replies, slug=slug if isinstance(slug, str) else None)


def handle(
    chat: OwnerChat,
    message: IncomingMessage,
    *,
    event: OwnerEvent | None = None,
    now: datetime | None = None,
) -> DialogOutcome | None:
    """Procesa un mensaje entrante contra el estado de diálogo del chat.

    Devuelve `DialogOutcome` cuando el motor atiende el mensaje (inicia, avanza,
    re-pregunta, cancela o confirma un diálogo), o `None` cuando debe seguir el flujo
    normal del menú en `owner/inbox.py`."""
    current_time = now or timezone.now()
    payload = (message.payload or "").strip()
    text = (message.text or "").strip()

    state = OwnerDialogState.objects.filter(chat_id=chat.chat_id).first()

    # 1. Expiración: un diálogo caducado nunca bloquea el chat (AC-05).
    if state is not None and state.expires_at <= current_time:
        if payload.startswith(DIALOG_PREFIX):
            outcome = DialogOutcome(
                menu.menu_replies(
                    chat, "⌛ La operación anterior caducó. Vuelve a empezar desde el menú."
                )
            )
            _delete_and_cache(state.pk, event, outcome)
            return outcome
        OwnerDialogState.objects.filter(pk=state.pk).delete()
        state = None

    # 2. Cancelación o salto explícito a otra opción del menú con diálogo abierto (AC-05).
    if state is not None:
        if payload == CANCEL_PAYLOAD or (message.type == "text" and text.lower() in CANCEL_WORDS):
            outcome = DialogOutcome(menu.menu_replies(chat, "❌ Operación cancelada."))
            _delete_and_cache(state.pk, event, outcome)
            return outcome
        if payload and not payload.startswith(DIALOG_PREFIX):
            if menu.parse_action_payload(payload) is not None:
                OwnerDialogState.objects.filter(pk=state.pk).delete()
                state = None
            elif payload.startswith(("owner:", "ops:")) or menu.answer(chat, payload) is not None:
                OwnerDialogState.objects.filter(pk=state.pk).delete()
                return None

    # 3. Inicio de una acción acotada desde el menú (`act:<pack>:<action_id>`).
    if state is None:
        parsed = menu.parse_action_payload(payload)
        if parsed is not None:
            return _start_action(chat, parsed[0], parsed[1], event=event, now=current_time)
        if payload.startswith(DIALOG_PREFIX):
            outcome = DialogOutcome(
                menu.menu_replies(
                    chat, "ℹ️ No hay ninguna operación abierta. Elige una opción del menú."
                )
            )
            _cache_only(event, outcome)
            return outcome
        return None

    # 4. Avance de un diálogo abierto.
    if state.tenant_id is None:
        return _advance_tenant_choice(chat, state, payload, event=event, now=current_time)
    return _advance_step(chat, state, message, payload, text, event=event, now=current_time)


def _start_action(
    chat: OwnerChat,
    pack_name: str,
    action_id: str,
    *,
    event: OwnerEvent | None,
    now: datetime,
) -> DialogOutcome | None:
    eligible = _eligible_tenants(chat, pack_name, action_id)
    if not eligible:
        return None
    action = _find_action(eligible[0], action_id)
    if action is None or not action.steps:
        return None

    expires = now + DIALOG_TTL
    if len(eligible) > 1:
        outcome = DialogOutcome([_render_tenant_choice(action, eligible, page=0)])
        with transaction.atomic(using="default"):
            OwnerDialogState.objects.update_or_create(
                chat_id=chat.chat_id,
                defaults={
                    "tenant_id": None,
                    "pack": pack_name,
                    "action_id": action_id,
                    "step": 0,
                    "collected": {},
                    "expires_at": expires,
                },
            )
            _save_cached_replies(event, outcome)
        return outcome

    tenant = eligible[0]
    rendered = _render_step(tenant, action, 0, {})
    if rendered is None:
        outcome = DialogOutcome(
            menu.menu_replies(chat, "ℹ️ Ahora mismo no hay opciones disponibles para esta acción."),
            slug=tenant.slug,
        )
        _cache_only(event, outcome)
        return outcome

    outcome = DialogOutcome([rendered], slug=tenant.slug)
    with transaction.atomic(using="default"):
        OwnerDialogState.objects.update_or_create(
            chat_id=chat.chat_id,
            defaults={
                "tenant_id": tenant.id,
                "pack": pack_name,
                "action_id": action_id,
                "step": 0,
                "collected": {},
                "expires_at": expires,
            },
        )
        _save_cached_replies(event, outcome)
    return outcome


def _advance_tenant_choice(
    chat: OwnerChat,
    state: OwnerDialogState,
    payload: str,
    *,
    event: OwnerEvent | None,
    now: datetime,
) -> DialogOutcome:
    eligible = _eligible_tenants(chat, state.pack, state.action_id)
    if not eligible:
        outcome = DialogOutcome(
            menu.menu_replies(chat, "⚠️ Ese negocio ya no está disponible para esta acción.")
        )
        _delete_and_cache(state.pk, event, outcome)
        return outcome
    action = _find_action(eligible[0], state.action_id)
    if action is None or not action.steps:
        outcome = DialogOutcome(menu.menu_replies(chat, "⚠️ Esa acción ya no está disponible."))
        _delete_and_cache(state.pk, event, outcome)
        return outcome

    expires = now + DIALOG_TTL
    collected = dict(state.collected)

    if payload.startswith(PAGE_PREFIX):
        page = _parse_page(payload)
        collected["page"] = page
        outcome = DialogOutcome([_render_tenant_choice(action, eligible, page=page)])
        _update_state_and_cache(
            state.pk, {"collected": collected, "expires_at": expires}, event, outcome
        )
        return outcome

    if payload.startswith(TENANT_PREFIX):
        chosen_hex = payload[len(TENANT_PREFIX) :]
        chosen = next((t for t in eligible if t.id.hex == chosen_hex), None)
        if chosen is not None:
            rendered = _render_step(chosen, action, 0, {})
            if rendered is None:
                outcome = DialogOutcome(
                    menu.menu_replies(
                        chat, "ℹ️ Ahora mismo no hay opciones disponibles para esta acción."
                    ),
                    slug=chosen.slug,
                )
                _delete_and_cache(state.pk, event, outcome)
                return outcome
            outcome = DialogOutcome([rendered], slug=chosen.slug)
            _update_state_and_cache(
                state.pk,
                {"tenant_id": chosen.id, "step": 0, "collected": {}, "expires_at": expires},
                event,
                outcome,
            )
            return outcome

    page = int(collected.get("page", 0)) if isinstance(collected.get("page"), int) else 0
    outcome = DialogOutcome(
        [
            _render_tenant_choice(
                action, eligible, page=page, error="Elige un negocio de la lista o pulsa Cancelar."
            )
        ]
    )
    _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
    return outcome


def _advance_step(
    chat: OwnerChat,
    state: OwnerDialogState,
    message: IncomingMessage,
    payload: str,
    text: str,
    *,
    event: OwnerEvent | None,
    now: datetime,
) -> DialogOutcome:
    tenant = next(
        (
            t
            for t in menu.action_tenants(chat)
            if t.id == state.tenant_id and t.pack is not None and t.pack.name == state.pack
        ),
        None,
    )
    action = _find_action(tenant, state.action_id) if tenant is not None else None
    if tenant is None or action is None or not (0 <= state.step < len(action.steps)):
        outcome = DialogOutcome(
            menu.menu_replies(chat, "⚠️ La operación ya no está disponible. Elige otra del menú.")
        )
        _delete_and_cache(state.pk, event, outcome)
        return outcome

    step = action.steps[state.step]
    collected = dict(state.collected)
    expires = now + DIALOG_TTL

    if isinstance(step, OwnerActionTargetStep):
        return _handle_target_step(
            chat, state, tenant, action, step, collected, payload, event=event, expires=expires
        )
    if isinstance(step, OwnerActionDateStep):
        return _handle_date_step(
            chat,
            state,
            tenant,
            action,
            step,
            collected,
            message,
            payload,
            text,
            event=event,
            now=now,
            expires=expires,
        )
    if isinstance(step, OwnerActionTextStep):
        return _handle_text_step(
            chat,
            state,
            tenant,
            action,
            step,
            collected,
            message,
            payload,
            text,
            event=event,
            expires=expires,
        )
    assert isinstance(step, OwnerActionConfirmStep)
    return _handle_confirm_step(
        chat, state, tenant, action, step, collected, payload, event=event, now=now, expires=expires
    )


def _handle_target_step(
    chat: OwnerChat,
    state: OwnerDialogState,
    tenant: LoadedTenant,
    action: OwnerAction,
    step: OwnerActionTargetStep,
    collected: dict[str, Any],
    payload: str,
    *,
    event: OwnerEvent | None,
    expires: datetime,
) -> DialogOutcome:
    opts = _resolve_options(tenant, step)
    if not opts:
        outcome = DialogOutcome(
            menu.menu_replies(chat, "ℹ️ Ahora mismo no hay opciones disponibles para esta acción."),
            slug=tenant.slug,
        )
        _delete_and_cache(state.pk, event, outcome)
        return outcome

    if payload.startswith(PAGE_PREFIX):
        page = _parse_page(payload)
        collected["page"] = page
        reply = _render_target_step(tenant, action, step, opts, page=page)
        outcome = DialogOutcome([reply], slug=tenant.slug)
        _update_state_and_cache(
            state.pk, {"collected": collected, "expires_at": expires}, event, outcome
        )
        return outcome

    if payload.startswith(OPTION_PREFIX):
        chosen_id = payload[len(OPTION_PREFIX) :]
        chosen = next((o for o in opts if o.id == chosen_id), None)
        if chosen is not None:
            collected["target"] = chosen.id
            collected["target_title"] = chosen.title
            collected.pop("page", None)
            return _move_next(chat, state, tenant, action, collected, event=event, expires=expires)

    page = int(collected.get("page", 0)) if isinstance(collected.get("page"), int) else 0
    reply = _render_target_step(
        tenant,
        action,
        step,
        opts,
        page=page,
        error="Elige una opción de la lista o pulsa Cancelar.",
    )
    outcome = DialogOutcome([reply], slug=tenant.slug)
    _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
    return outcome


def _handle_date_step(
    chat: OwnerChat,
    state: OwnerDialogState,
    tenant: LoadedTenant,
    action: OwnerAction,
    step: OwnerActionDateStep,
    collected: dict[str, Any],
    message: IncomingMessage,
    payload: str,
    text: str,
    *,
    event: OwnerEvent | None,
    now: datetime,
    expires: datetime,
) -> DialogOutcome:
    if message.type != "text" or payload:
        reply = _render_date_step(
            step, error="Escribe la fecha como texto (DD/MM/AAAA) o pulsa Cancelar."
        )
        outcome = DialogOutcome([reply], slug=tenant.slug)
        _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
        return outcome

    parsed = _parse_date(text)
    if parsed is None:
        reply = _render_date_step(
            step, error="Fecha no válida. Escríbela como DD/MM/AAAA (por ejemplo, 15/06/2027)."
        )
        outcome = DialogOutcome([reply], slug=tenant.slug)
        _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
        return outcome

    today = now.astimezone(tenant.info.timezone).date()
    if parsed < today:
        reply = _render_date_step(
            step, error="La fecha no puede ser pasada. Escribe hoy o un día futuro (DD/MM/AAAA)."
        )
        outcome = DialogOutcome([reply], slug=tenant.slug)
        _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
        return outcome

    if step.valid_range is not None:
        valid_range = step.valid_range(_pack_context(tenant))
        if valid_range is not None:
            start, end = valid_range
            if parsed < start or parsed > end:
                reply = _render_date_step(
                    step,
                    error=(
                        "Esa fecha está fuera del calendario del negocio "
                        f"({start.strftime('%d/%m/%Y')} - {end.strftime('%d/%m/%Y')})."
                    ),
                )
                outcome = DialogOutcome([reply], slug=tenant.slug)
                _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
                return outcome

    if step.reject is not None:
        motivo = step.reject(_pack_context(tenant), parsed)
        if motivo is not None:
            outcome = DialogOutcome([_render_date_step(step, error=motivo)], slug=tenant.slug)
            _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
            return outcome

    collected["date"] = parsed.isoformat()
    return _move_next(chat, state, tenant, action, collected, event=event, expires=expires)


def _handle_text_step(
    chat: OwnerChat,
    state: OwnerDialogState,
    tenant: LoadedTenant,
    action: OwnerAction,
    step: OwnerActionTextStep,
    collected: dict[str, Any],
    message: IncomingMessage,
    payload: str,
    text: str,
    *,
    event: OwnerEvent | None,
    expires: datetime,
) -> DialogOutcome:
    if message.type != "text" or payload:
        reply = _render_text_step(step, error="Escribe el texto en un mensaje o pulsa Cancelar.")
        outcome = DialogOutcome([reply], slug=tenant.slug)
        _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
        return outcome

    if not text:
        reply = _render_text_step(step, error="Escribe un texto breve o pulsa Cancelar.")
        outcome = DialogOutcome([reply], slug=tenant.slug)
        _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
        return outcome

    if len(text) > step.max_length:
        reply = _render_text_step(
            step,
            error=(
                f"Demasiado largo ({len(text)} caracteres; máximo {step.max_length}). "
                "Escríbelo más corto."
            ),
        )
        outcome = DialogOutcome([reply], slug=tenant.slug)
        _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
        return outcome

    collected["text"] = text
    return _move_next(chat, state, tenant, action, collected, event=event, expires=expires)


def _handle_confirm_step(
    chat: OwnerChat,
    state: OwnerDialogState,
    tenant: LoadedTenant,
    action: OwnerAction,
    step: OwnerActionConfirmStep,
    collected: dict[str, Any],
    payload: str,
    *,
    event: OwnerEvent | None,
    now: datetime,
    expires: datetime,
) -> DialogOutcome:
    if payload != CONFIRM_PAYLOAD:
        reply = _render_confirm_step(
            tenant,
            action,
            step,
            collected,
            error="Pulsa Confirmar para aplicar o Cancelar para salir.",
        )
        outcome = DialogOutcome([reply], slug=tenant.slug)
        _update_state_and_cache(state.pk, {"expires_at": expires}, event, outcome)
        return outcome

    answers = _answers_from(collected)
    ctx = _pack_context(tenant)
    try:
        write = action.apply(ctx, answers)
    except OwnerActionError as exc:
        outcome = DialogOutcome(menu.menu_replies(chat, f"⚠️ {exc}"), slug=tenant.slug)
        _delete_and_cache(state.pk, event, outcome)
        return outcome

    special_id = PurePosixPath(write.path).stem
    if not special_id or len(special_id) > _MAX_SPECIAL_ID:
        log.error(
            "owner dialog: special_id inválido para %s/%s (len=%d)",
            state.pack,
            action.id,
            len(special_id),
        )
        outcome = DialogOutcome(
            menu.menu_replies(chat, "⚠️ No se pudo registrar el cambio ahora; avisa a soporte."),
            slug=tenant.slug,
        )
        _delete_and_cache(state.pk, event, outcome)
        return outcome

    fecha = answers.date or now.astimezone(tenant.info.timezone).date()
    outcome = DialogOutcome(
        menu.menu_replies(chat, "✅ Cambio registrado. Se aplicará en unos segundos."),
        slug=tenant.slug,
    )
    with transaction.atomic(using="default"):
        requests.enqueue_apply(
            tenant.id,
            pack=state.pack,
            action=action.id,
            target=answers.target or "",
            fecha=fecha,
            reason=answers.text or "",
            special_id=special_id,
            dataset=write.dataset,
            path=write.path,
            content=write.content,
        )
        OwnerDialogState.objects.filter(pk=state.pk).delete()
        _save_cached_replies(event, outcome)
    return outcome


def _move_next(
    chat: OwnerChat,
    state: OwnerDialogState,
    tenant: LoadedTenant,
    action: OwnerAction,
    collected: dict[str, Any],
    *,
    event: OwnerEvent | None,
    expires: datetime,
) -> DialogOutcome:
    next_index = state.step + 1
    if next_index >= len(action.steps):
        outcome = DialogOutcome(
            menu.menu_replies(chat, "⚠️ La operación terminó sin paso de confirmación."),
            slug=tenant.slug,
        )
        _delete_and_cache(state.pk, event, outcome)
        return outcome

    rendered = _render_step(tenant, action, next_index, collected)
    if rendered is None:
        outcome = DialogOutcome(
            menu.menu_replies(chat, "ℹ️ Ahora mismo no hay opciones disponibles para esta acción."),
            slug=tenant.slug,
        )
        _delete_and_cache(state.pk, event, outcome)
        return outcome

    outcome = DialogOutcome([rendered], slug=tenant.slug)
    _update_state_and_cache(
        state.pk,
        {"step": next_index, "collected": collected, "expires_at": expires},
        event,
        outcome,
    )
    return outcome


# ── Renderizado (respetando `core.limits`, C-03) ────────────────────────────


def _render_step(
    tenant: LoadedTenant, action: OwnerAction, step_index: int, collected: dict[str, Any]
) -> Reply | None:
    step = action.steps[step_index]
    if isinstance(step, OwnerActionTargetStep):
        opts = _resolve_options(tenant, step)
        if not opts:
            return None
        return _render_target_step(tenant, action, step, opts, page=0)
    if isinstance(step, OwnerActionDateStep):
        return _render_date_step(step)
    if isinstance(step, OwnerActionTextStep):
        return _render_text_step(step)
    assert isinstance(step, OwnerActionConfirmStep)
    return _render_confirm_step(tenant, action, step, collected)


def _render_tenant_choice(
    action: OwnerAction,
    eligible: list[LoadedTenant],
    *,
    page: int,
    error: str | None = None,
) -> Reply:
    body = f"*{action.title}*\n¿Para qué negocio?"
    if error:
        body = f"⚠️ {error}\n\n{body}"
    items = [
        (f"{TENANT_PREFIX}{t.id.hex}", cut_utf16(t.info.name, MAX_ROW_TITLE)) for t in eligible
    ]
    return _render_choice_list(body, "Elegir negocio", items, page=page)


def _render_target_step(
    tenant: LoadedTenant,
    action: OwnerAction,
    step: OwnerActionTargetStep,
    opts: list[OwnerActionOption],
    *,
    page: int,
    error: str | None = None,
) -> Reply:
    body = f"*{action.title}* ({tenant.info.name})\n{step.label}"
    if error:
        body = f"⚠️ {error}\n\n{body}"
    items = [
        (f"{OPTION_PREFIX}{opt.id}", cut_utf16(opt.title, MAX_ROW_TITLE))
        for opt in opts
        if len(f"{OPTION_PREFIX}{opt.id}".encode()) <= MAX_ID_BYTES
    ]
    return _render_choice_list(body, "Elegir opción", items, page=page)


def _render_choice_list(
    body: str, button_label: str, items: list[tuple[str, str]], *, page: int
) -> Reply:
    """Lista paginada que respeta siempre `MAX_LIST_ROWS` (10), reservando fila para
    Cancelar y, cuando hay más de 9 opciones, fila de navegación."""
    max_without_paging = MAX_LIST_ROWS - 1  # 9 opciones + Cancelar
    if len(items) <= max_without_paging:
        rows = [row(pid, title) for pid, title in items]
        rows.append(row(CANCEL_PAYLOAD, "❌ Cancelar"))
        return list_msg(body[:MAX_INTERACTIVE_BODY], button_label, [section(None, rows)])

    per_page = MAX_LIST_ROWS - 2  # 8 opciones + Siguiente/Inicio + Cancelar
    total_pages = (len(items) + per_page - 1) // per_page
    current = page % total_pages
    chunk = items[current * per_page : (current + 1) * per_page]
    next_page = (current + 1) % total_pages
    nav_title = "⬅️ Ver inicio" if next_page == 0 else f"➡️ Más ({current + 2}/{total_pages})"
    rows = [row(pid, title) for pid, title in chunk]
    rows.append(row(f"{PAGE_PREFIX}{next_page}", nav_title))
    rows.append(row(CANCEL_PAYLOAD, "❌ Cancelar"))
    return list_msg(body[:MAX_INTERACTIVE_BODY], button_label, [section(None, rows)])


def _render_date_step(step: OwnerActionDateStep, *, error: str | None = None) -> Reply:
    body = f"{step.label}\nEscribe la fecha como DD/MM/AAAA (por ejemplo, 15/06/2027)."
    if error:
        body = f"⚠️ {error}\n\n{body}"
    return buttons_msg(body[:MAX_INTERACTIVE_BODY], [button(CANCEL_PAYLOAD, "❌ Cancelar")])


def _render_text_step(step: OwnerActionTextStep, *, error: str | None = None) -> Reply:
    body = f"{step.label}\n(Máximo {step.max_length} caracteres.)"
    if error:
        body = f"⚠️ {error}\n\n{body}"
    return buttons_msg(body[:MAX_INTERACTIVE_BODY], [button(CANCEL_PAYLOAD, "❌ Cancelar")])


def _render_confirm_step(
    tenant: LoadedTenant,
    action: OwnerAction,
    step: OwnerActionConfirmStep,
    collected: dict[str, Any],
    *,
    error: str | None = None,
) -> Reply:
    lines = [f"*{action.title}* — {tenant.info.name}"]
    target_label = collected.get("target_title") or collected.get("target")
    if isinstance(target_label, str) and target_label:
        lines.append(f"• Selección: {target_label}")
    raw_date = collected.get("date")
    if isinstance(raw_date, str) and raw_date:
        try:
            formatted = date.fromisoformat(raw_date).strftime("%d/%m/%Y")
        except ValueError:
            formatted = raw_date
        lines.append(f"• Fecha: {formatted}")
    raw_text = collected.get("text")
    if isinstance(raw_text, str) and raw_text:
        lines.append(f"• Motivo: {raw_text}")
    if step.details is not None:
        for detail in step.details(_pack_context(tenant), _answers_from(collected)):
            lines.append(f"• {detail}")
    lines.append("")
    lines.append(step.label)
    body = "\n".join(lines)
    if error:
        body = f"⚠️ {error}\n\n{body}"
    return buttons_msg(
        body[:MAX_INTERACTIVE_BODY],
        [button(CONFIRM_PAYLOAD, "✅ Confirmar"), button(CANCEL_PAYLOAD, "❌ Cancelar")],
    )


# ── Utilidades puras y persistencia ────────────────────────────────────────


def _eligible_tenants(chat: OwnerChat, pack_name: str, action_id: str) -> list[LoadedTenant]:
    return [
        t
        for t in menu.action_tenants(chat)
        if t.pack is not None
        and t.pack.name == pack_name
        and _find_action(t, action_id) is not None
    ]


def _find_action(tenant: LoadedTenant | None, action_id: str) -> OwnerAction | None:
    if tenant is None or tenant.pack is None:
        return None
    for action in tenant.pack.owner_actions:
        if action.id == action_id:
            return action
    return None


def _pack_context(tenant: LoadedTenant) -> PackContext:
    return build_context(tenant, Channel.MAIN, contact=None, state={}, event_id=None)


def _resolve_options(tenant: LoadedTenant, step: OwnerActionTargetStep) -> list[OwnerActionOption]:
    return [
        opt
        for opt in step.options(_pack_context(tenant))
        if len(f"{OPTION_PREFIX}{opt.id}".encode()) <= MAX_ID_BYTES
    ]


def _answers_from(collected: dict[str, Any]) -> OwnerActionAnswers:
    raw_target = collected.get("target")
    raw_date = collected.get("date")
    raw_text = collected.get("text")
    return OwnerActionAnswers(
        target=raw_target if isinstance(raw_target, str) else None,
        date=date.fromisoformat(raw_date) if isinstance(raw_date, str) else None,
        text=raw_text if isinstance(raw_text, str) else None,
    )


def _parse_date(text: str) -> date | None:
    match = _DMY_RE.match(text)
    if match:
        day, month, year = int(match[1]), int(match[2]), int(match[3])
        try:
            return date(year, month, day)
        except ValueError:
            return None
    match = _ISO_RE.match(text)
    if match:
        year, month, day = int(match[1]), int(match[2]), int(match[3])
        try:
            return date(year, month, day)
        except ValueError:
            return None
    return None


def _parse_page(payload: str) -> int:
    try:
        return max(0, int(payload[len(PAGE_PREFIX) :]))
    except ValueError:
        return 0


def _save_cached_replies(event: OwnerEvent | None, outcome: DialogOutcome) -> None:
    if event is None or not isinstance(event.payload, dict):
        return
    OwnerEvent.objects.filter(id=event.id).update(
        payload={
            **event.payload,
            DIALOG_REPLIES_KEY: {
                "replies": [dump_outbound(r) for r in outcome.replies],
                "slug": outcome.slug,
            },
        }
    )


def _cache_only(event: OwnerEvent | None, outcome: DialogOutcome) -> None:
    if event is None:
        return
    with transaction.atomic(using="default"):
        _save_cached_replies(event, outcome)


def _delete_and_cache(state_pk: Any, event: OwnerEvent | None, outcome: DialogOutcome) -> None:
    with transaction.atomic(using="default"):
        OwnerDialogState.objects.filter(pk=state_pk).delete()
        _save_cached_replies(event, outcome)


def _update_state_and_cache(
    state_pk: Any, updates: dict[str, Any], event: OwnerEvent | None, outcome: DialogOutcome
) -> None:
    with transaction.atomic(using="default"):
        OwnerDialogState.objects.filter(pk=state_pk).update(**updates)
        _save_cached_replies(event, outcome)
