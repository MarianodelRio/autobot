"""Phone-number and event-owner rules shared by the platform and the packs."""

import re
from collections.abc import Mapping, Sequence

from core.text import strip_html

_PHONE_MIN_DIGITS = 7
_PHONE_MAX_DIGITS = 15


def phone_key(value: str | None) -> str:
    """Digits only; a bare 9-digit (Spanish) number gets the 34 prefix, so '600 11 22 33',
    '+34600112233' and '34600112233' compare equal."""
    digits = re.sub(r"\D", "", value or "")
    return "34" + digits if len(digits) == 9 else digits


def description_phone(text: str | None) -> str | None:
    """The number of a 'Telefono:' line in an event description (the legacy way to tie a
    manual appointment to a contact), or None. 'Tel:' is not recognised; the number needs
    7-15 digits (E.164 range). The single rule of the Calendar client and the salon pack.
    Only the line's own text counts: the value stops at the line break, so a field written
    below in the same description never gets folded into the number."""
    if not text:
        return None
    match = re.search(r"tel[eé]fono\s*:\s*(\+?[\d \t.()\-]{6,})", strip_html(text), re.IGNORECASE)
    if match:
        # Strip formatting, then remove a leading '+' or '00' to normalise to
        # digits-only (WhatsApp sends numbers without '+'; this avoids mismatches with
        # manually created events that may have '+34...' or '0034...' in the description)
        stripped = re.sub(r"[ \t\-.()]", "", match.group(1))
        if stripped.startswith("+"):
            stripped = stripped[1:]
        elif stripped.startswith("00"):
            stripped = stripped[2:]
        digits = re.sub(r"\D", "", stripped)
        if _PHONE_MIN_DIGITS <= len(digits) <= _PHONE_MAX_DIGITS:
            # Normalise Spanish numbers written without country code:
            # 9-digit numbers (e.g. '600000001') -> '34600000001'
            if len(digits) == 9:
                stripped = "34" + stripped
            return stripped
    return None


def description_waid(text: str | None) -> str | None:
    """The id of the 'WaId:' line of an event description (the other legacy tie to a
    contact), or None. It must open its line, as the bot wrote it: one mentioned inside a
    note is not the owner."""
    match = re.search(r"^\s*waid\s*:\s*(\S+)", strip_html(text or ""), re.I | re.M)
    return match[1] if match else None


def event_belongs(
    private: Mapping[str, str],
    description: str | None,
    contact_id: str,
    phone: str | None,
    external_id: str | None,
    alias_ids: Sequence[str] = (),
) -> bool:
    """Whether a calendar event is the contact's: its `fp_contact` mark, or (only when it
    has none) the legacy WaId / Telefono lines. The single rule of the Calendar client
    and the salon pack."""
    owner = private.get("fp_contact")
    if owner:
        return owner in (contact_id, *alias_ids)
    waid, number = description_waid(description), description_phone(description)
    return bool(
        (waid and external_id and waid == external_id)
        or (number and phone and phone_key(number) == phone_key(phone))
    )
