"""Telegram Bot API adapter: lists and buttons map to inline keyboards. The same adapter serves a
business's own bot (`main` channel) and the platform's test bot: only the token
and the routing change.

The API URL carries the bot token: logs only hold exception names, status and error codes.
"""

import hmac
import html
import logging
import re
from datetime import UTC, datetime
from typing import Any, Literal, cast
from uuid import UUID

import httpx
from django.http import HttpRequest

from autobot.channels.base import (
    Ambiguous,
    ErrorClass,
    InboundItem,
    ParsedItem,
    Rejected,
    RetryLater,
    SendOutcome,
    Sent,
)
from autobot.channels.http_outcome import clamp_retry_after, safe_json_dict
from autobot.channels.payload import clean_payload
from autobot.channels.telegram.types import Callback, Message
from autobot.tenancy.schema import TelegramChannel, TelegramSecrets
from core.limits import MAX_ID_BYTES, MAX_TEXT, cut_utf16, utf16_len
from core.messages import IncomingMessage
from core.proactive import ProactiveMessage
from core.replies import Button, Buttons, List, Text
from core.serialization import Outbound

log = logging.getLogger(__name__)

API_URL = "https://api.telegram.org"
TIMEOUT_S = 10.0
SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
MAX_MESSAGE_UTF16 = 4096  # Telegram counts UTF-16 code units, after entity parsing
MAX_BUTTON_TEXT = 64
NO_PREVIEW = {"is_disabled": True}  # WhatsApp shows no link preview; Telegram does
# WhatsApp's *bold*: asterisks at word edges, with no space inside them ("2*3*4" and
# "a * b * c" stay as they are, as in WhatsApp).
BOLD = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]*?\S)\*(?![\w*])")
ITALIC = re.compile(r"(?<![\w_])_(?=\S)([^_\n]*?\S)_(?![\w_])")
# What a message carries when it is the person sending something that is not text: the
# bot answers that it cannot read it. A message with none of these (and no text) is a
# service message.
MEDIA_KEYS = frozenset(
    {
        "animation",
        "audio",
        "contact",
        "dice",
        "document",
        "game",
        "invoice",
        "location",
        "paid_media",
        "photo",
        "poll",
        "sticker",
        "story",
        "venue",
        "video",
        "video_note",
        "voice",
    }
)
PARAM = re.compile(r"\{(\d+)\}")

# `None` is the platform's test bot, which has no tenant document channel.
type Channel = TelegramChannel | None


class TelegramAdapter:
    type: Literal["telegram"] = "telegram"

    def __init__(self, client: httpx.Client | None = None) -> None:
        self.client = client or httpx.Client(timeout=TIMEOUT_S)

    # ── Inbound ───────────────────────────────────────────────────────────

    def verify(self, request: HttpRequest, channel: Channel, secrets: TelegramSecrets) -> bool:
        """The `secret_token` given to setWebhook comes back in a header."""
        received = request.headers.get(SECRET_HEADER, "")
        expected = secrets.webhook_secret.get_secret_value()
        # As bytes: compare_digest raises on non-ASCII str (headers are decoded as latin-1).
        return hmac.compare_digest(received.encode(), expected.encode())

    def parse(self, body: dict[str, Any], channel: Channel) -> list[ParsedItem]:
        """One update → at most one item. Only private chats with people; groups,
        channels, bots and other update types are ignored."""
        body = clean_payload(body)  # what is stored must be accepted by jsonb
        update_id = body.get("update_id")
        if not isinstance(update_id, int) or isinstance(update_id, bool):
            return []
        message = body.get("message")
        callback = body.get("callback_query")
        if isinstance(message, dict):
            incoming = _message(cast(Message, message))
            sender = message.get("from")
            chat = message.get("chat")
        elif isinstance(callback, dict):
            incoming = _callback(cast(Callback, callback))
            sender = callback.get("from")
            inner = callback.get("message")
            chat = inner.get("chat") if isinstance(inner, dict) else None
        else:
            return []
        if incoming is None or not _private(chat, sender):
            return []
        assert isinstance(sender, dict)  # checked by _private
        name = sender.get("first_name")
        return [
            InboundItem(
                provider_event_id=str(update_id),
                external_id=str(sender["id"]),
                display_name=name[:200] if isinstance(name, str) and name else None,
                phone=None,
                message=incoming,
                payload=body,
            )
        ]

    def synthetic_text(self, payload: dict[str, Any], text: str) -> dict[str, Any]:
        callback = payload.get("callback_query") or {}
        sender: dict[str, Any] = callback.get("from") or payload["message"]["from"]
        return {
            "update_id": payload["update_id"],
            "message": {
                "message_id": 0,
                "from": sender,
                "chat": {"id": sender["id"], "type": "private"},
                "date": int(datetime.now(UTC).timestamp()),
                "text": text,
            },
        }

    def acknowledge(
        self, payload: dict[str, Any], channel: Channel, secrets: TelegramSecrets
    ) -> None:
        """answerCallbackQuery, so the client stops showing the button as loading. A
        failure is logged and ignored."""
        callback = payload.get("callback_query")
        query_id = callback.get("id") if isinstance(callback, dict) else None
        if not isinstance(query_id, str):
            return
        try:
            response = self.client.post(
                _url(secrets, "answerCallbackQuery"), json={"callback_query_id": query_id}
            )
        except httpx.HTTPError as e:
            log.warning("Telegram answerCallbackQuery failed: %s", type(e).__name__)
            return
        if not response.is_success:
            log.warning("Telegram answerCallbackQuery failed: %s", _describe(response))

    # ── Outbound ──────────────────────────────────────────────────────────

    def render(self, out: Outbound, channel: Channel) -> dict[str, Any]:
        """sendMessage parameters (without chat_id), with parse_mode HTML."""
        problems = overflow(out)
        if problems:  # the common limits count code points; Telegram counts UTF-16
            log.warning("Telegram message truncated: %s", "; ".join(problems))
        header, body, buttons = _parts(out)
        if header:
            header = cut_utf16(header, MAX_MESSAGE_UTF16 - 1)  # room for the line break
        budget = MAX_MESSAGE_UTF16 - (utf16_len(header) + 1 if header else 0)
        text = _html(cut_utf16(body, budget))
        if header:
            text = f"<b>{html.escape(header, quote=False)}</b>\n{text}"
        rendered: dict[str, Any] = {
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": NO_PREVIEW,
        }
        if buttons:
            rendered["reply_markup"] = {
                "inline_keyboard": [
                    [{"text": b.title[:MAX_BUTTON_TEXT], "callback_data": b.id}] for b in buttons
                ]
            }
        return rendered

    def send(
        self,
        rendered: dict[str, Any],
        recipient: str,
        channel: Channel,
        secrets: TelegramSecrets,
        outbound_id: UUID,
    ) -> SendOutcome:
        """`recipient` is the chat id (the user's id, in a private chat)."""
        try:
            response = self.client.post(
                _url(secrets, "sendMessage"), json={**rendered, "chat_id": recipient}
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
            log.warning("Telegram send not connected: %s", type(e).__name__)
            return RetryLater(kind="network")
        except httpx.HTTPError as e:  # never str(e): it may carry the URL with the token
            log.warning("Telegram send ambiguous: %s", type(e).__name__)
            return Ambiguous(type(e).__name__, transport=True)
        outcome = classify(response)
        if not isinstance(outcome, Sent):
            log.warning("Telegram send %s: %s", type(outcome).__name__, _describe(response))
        return outcome

    def probe(self, channel: Channel, secrets: TelegramSecrets) -> bool:
        """`getMe`: sends nothing."""
        try:
            response = self.client.post(_url(secrets, "getMe"), json={})
        except httpx.HTTPError as e:
            log.warning("Telegram probe failed: %s", type(e).__name__)
            return False
        return response.status_code < 500


class TelegramApiError(Exception):
    """A Bot API call other than sendMessage failed: status and error code only."""

    def __init__(self, status: int, error_code: object) -> None:
        super().__init__(f"HTTP {status}, error {error_code}")
        self.status = status


def call(
    client: httpx.Client,
    secrets: TelegramSecrets,
    method: str,
    params: dict[str, Any],
    timeout_s: float = TIMEOUT_S,
) -> Any:
    """A Bot API method (getUpdates, setWebhook…) for the operation commands: its
    `result`, or `TelegramApiError`. Never logs nor raises the URL (it holds the token)."""
    try:
        response = client.post(_url(secrets, method), json=params, timeout=timeout_s)
    except httpx.HTTPError as e:
        raise TelegramApiError(0, type(e).__name__) from None
    data = safe_json_dict(response)
    if not response.is_success or data.get("ok") is not True:
        raise TelegramApiError(response.status_code, data.get("error_code"))
    return data.get("result")


def classify(response: httpx.Response) -> SendOutcome:
    """Telegram's answer → `SendOutcome`."""
    status = response.status_code
    data = safe_json_dict(response)
    reason = _describe(response)
    if 200 <= status < 300:
        result = data.get("result") if data.get("ok") is True else None
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if message_id is None:
            return Ambiguous("2xx without a message_id")
        return Sent(str(message_id))
    if status == 401:
        return Rejected(reason, "auth")
    if status == 403:  # the user blocked the bot
        return Rejected(reason, "recipient")
    if status == 429:
        parameters = data.get("parameters")
        after = parameters.get("retry_after") if isinstance(parameters, dict) else None
        return RetryLater(_seconds(after), "rate")
    if status >= 500:
        # The request may have reached Telegram and been acted on despite the error
        # answer: never retried blindly, only left `unknown`.
        return Ambiguous(reason, transport=True)
    if 400 <= status < 500:
        return Rejected(reason, "other")
    return Ambiguous(reason)


def overflow(out: Outbound) -> list[str]:
    """What exceeds Telegram's own limits once rendered (the message counted in UTF-16,
    with header and list descriptions). Empty when it fits; the conversation tests fail
    otherwise."""
    header, body, buttons = _parts(out)
    size = utf16_len(body) + (utf16_len(header) + 1 if header else 0)
    problems = []
    if size > MAX_MESSAGE_UTF16:
        problems.append(f"message has {size} UTF-16 units (max {MAX_MESSAGE_UTF16})")
    problems += [
        f"button id has {len(b.id.encode())} bytes (max {MAX_ID_BYTES})"
        for b in buttons
        if len(b.id.encode()) > MAX_ID_BYTES
    ]
    return problems


# ── Helpers ───────────────────────────────────────────────────────────────


def _url(secrets: TelegramSecrets, method: str) -> str:
    return f"{API_URL}/bot{secrets.bot_token.get_secret_value()}/{method}"


def _private(chat: object, sender: object) -> bool:
    return (
        isinstance(chat, dict)
        and chat.get("type") == "private"
        and isinstance(sender, dict)
        and isinstance(sender.get("id"), int)
        and not sender.get("is_bot", False)
    )


def _message(message: Message) -> IncomingMessage | None:
    date = message.get("date")
    if not isinstance(date, int) or isinstance(date, bool):
        return None
    try:
        received_at = datetime.fromtimestamp(date, UTC)
    except ValueError, OverflowError, OSError:  # an absurd date: not a real message
        log.warning("Telegram message with an invalid date dropped")
        return None
    text = message.get("text")
    if not isinstance(text, str):
        if MEDIA_KEYS.isdisjoint(message):
            # A service message (someone joined, a pinned message, a title change…): not
            # the person writing, never answered.
            return None
        return IncomingMessage("unsupported", None, None, received_at)  # sticker, photo…
    if not text.strip():
        return None
    return IncomingMessage("text", text.strip()[:MAX_TEXT], None, received_at)


def _callback(callback: Callback) -> IncomingMessage | None:
    data = callback.get("data")
    if not isinstance(data, str) or not data or len(data.encode()) > MAX_ID_BYTES:
        return None
    # A callback carries no date of its own: the time it is parsed (the runtime keeps the
    # inbound_event's received_at).
    return IncomingMessage("button", None, data, datetime.now(UTC))


def _parts(out: Outbound) -> tuple[str | None, str, list[Button]]:
    """Header (bold first line), body and buttons. Footers are dropped; list rows become
    one button each, with their descriptions added to the body as `title: description`
    (Telegram buttons have no description)."""
    match out:
        case Text():
            return None, out.body, []
        case Buttons():
            return out.header, out.body, out.buttons
        case List():
            buttons = []
            extras = []
            for row in (r for s in out.sections for r in s.rows):
                if not row.description:
                    buttons.append(Button(row.id, row.title))
                elif row.description.startswith(row.title):
                    buttons.append(Button(row.id, row.description))
                else:
                    buttons.append(Button(row.id, row.title))
                    extras.append(f"{row.title}: {row.description}")
            body = "\n\n".join([out.body, "\n".join(extras)]) if extras else out.body
            return out.header, body, buttons
        case ProactiveMessage():
            text = _fill(out.template.text, out.params)
            titles = out.template.buttons
            return (
                None,
                text,
                [Button(p, t) for p, t in zip(out.button_payloads, titles, strict=False)],
            )


def _fill(text: str, params: list[str]) -> str:
    """Put the parameters in `{1}`, `{2}`… in one pass: a parameter that contains `{2}`
    (e.g. a contact's name) is never filled in again."""

    def param(match: re.Match[str]) -> str:
        n = int(match[1])
        return params[n - 1] if 0 < n <= len(params) else match[0]

    return PARAM.sub(param, text)


def _html(text: str) -> str:
    """Escape for parse_mode HTML and turn WhatsApp's `*bold*` and `_italic_` into
    `<b>bold</b>` and `<i>italic</i>`."""
    escaped = html.escape(text, quote=False)
    whole = ITALIC.sub(r"<i>\1</i>", BOLD.sub(r"<b>\1</b>", escaped))
    if _nested(whole):
        return whole
    # Crossed markers (`*a _b* c_`) would give badly nested HTML, which Telegram refuses:
    # italics are then applied only inside one bold span or one stretch of plain text.
    out: list[str] = []
    end = 0
    for bold in BOLD.finditer(escaped):
        out.append(_italic(escaped[end : bold.start()]))
        out.append(f"<b>{_italic(bold[1])}</b>")
        end = bold.end()
    out.append(_italic(escaped[end:]))
    return "".join(out)


def _italic(text: str) -> str:
    return ITALIC.sub(r"<i>\1</i>", text)


def _nested(html_text: str) -> bool:
    """Do the `<b>` and `<i>` tags of `html_text` open and close in a proper order?"""
    stack: list[str] = []
    for tag in re.findall(r"</?[bi]>", html_text):
        if tag[1] != "/":
            stack.append(tag[1])
        elif not stack or stack.pop() != tag[2]:
            return False
    return not stack


# The only parts of Telegram's `description` that are kept ("Bad Request: chat not found"):
# fixed phrases that name the cause, never free text (a description may echo user data).
# Each maps to the error class it means.
_DESCRIPTIONS: dict[str, ErrorClass] = {
    "chat not found": "undeliverable",
    "user is deactivated": "undeliverable",
    "bot can't initiate conversation with a user": "undeliverable",
    "bot was blocked by the user": "blocked",
}
_STORED = re.compile(r"HTTP (\d{3})(?:, error (\d+))?(?: \(([^)]*)\))?")


def _description(data: dict[str, Any]) -> str | None:
    text = data.get("description")
    if not isinstance(text, str):
        return None
    lowered = text.lower()
    return next((phrase for phrase in _DESCRIPTIONS if phrase in lowered), None)


def _describe(response: httpx.Response) -> str:
    """Status, error code and, when it is one of a few known causes, a short phrase:
    never the free-text description nor the URL."""
    data = safe_json_dict(response)
    code = data.get("error_code")
    phrase = _description(data)
    return (
        f"HTTP {response.status_code}"
        + (f", error {code}" if code is not None else "")
        + (f" ({phrase})" if phrase is not None else "")
    )


def error_class(last_error: str) -> ErrorClass:
    """The class of a stored `last_error` of a Telegram send (pure)."""
    match = _STORED.search(last_error)
    if match is None:
        return "other"
    status = int(match[1])
    if match[3] in _DESCRIPTIONS:
        return _DESCRIPTIONS[match[3]]
    if status == 401:
        return "auth"
    if status == 403:  # the user blocked the bot
        return "blocked"
    if status == 429:
        return "rate"
    return "other"


def _seconds(value: object) -> float | None:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return None
    return clamp_retry_after(float(value))
