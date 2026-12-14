# utils/parser.py
"""
Robust parser for Google Calendar event descriptions.
All functions: case insensitive, tolerant of spaces, never raise exceptions.
"""

import logging
import re
from collections.abc import Mapping

from core.text import fold as _norm
from core.text import strip_html as _strip_html

log = logging.getLogger(__name__)

_PHONE_MIN_DIGITS = 7
_PHONE_MAX_DIGITS = 15


def parse_name(text: str | None) -> str | None:
    """Extract name from 'Nombre: ...' field."""
    if not text:
        return None
    text = _strip_html(text)
    match = re.search(r"nombre\s*:\s*(.+)", text, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return None


def parse_external_id(text: str | None) -> str | None:
    """Extract WhatsApp Business-Scoped User ID from 'WaId:' field."""
    if not text:
        return None
    text = _strip_html(text)
    match = re.search(r"waid\s*:\s*([^\s]+)", text, re.IGNORECASE)
    return match.group(1) if match else None


def parse_phone(text: str | None) -> str | None:
    """
    Extract phone number from 'Telefono:' field.
    Returns None if the stripped digit count is outside 7–15 (E.164 range).
    """
    if not text:
        return None
    text = _strip_html(text)
    match = re.search(r"tel[eé]fono\s*:\s*(\+?[\d\s\-]{6,})", text, re.IGNORECASE)
    if match:
        # Strip formatting, then remove leading '+' to normalise to digits-only
        # (WhatsApp sends numbers without '+'; this avoids mismatches with
        # manually created events that may have '+34...' in the description)
        stripped = re.sub(r"[\s\-]", "", match.group(1)).lstrip("+")
        digits = re.sub(r"\D", "", stripped)
        if _PHONE_MIN_DIGITS <= len(digits) <= _PHONE_MAX_DIGITS:
            # Normalise Spanish numbers written without country code:
            # 9-digit numbers (e.g. '600000001') → '34600000001'
            if len(digits) == 9:
                stripped = "34" + stripped
            return stripped
    return None


def parse_status(text: str | None) -> str | None:
    """Returns 'pendiente', 'confirmada', or None."""
    if not text:
        return None
    text = _strip_html(text)
    match = re.search(r"estado\s*:\s*(\w+)", text, re.IGNORECASE)
    if match:
        val = _norm(match.group(1))
        if val in ("pendiente", "confirmada"):
            return val
    return None


def parse_cfg(title: str | None) -> dict[str, str] | None:
    """
    Parse [CFG] event titles.
    Returns dict with key 'type' and optional 'start'/'end' strings.
    Types: 'cerrado', 'vacaciones', 'horario'
    A closing time of '24:00' means the end of the day; an impossible time gives 'cerrado'.
    Example: {'type': 'horario', 'start': '10:00', 'end': '13:00'}
    Tolerant of: accents, extra spaces, en-dash vs hyphen, no space before time.
    """
    if not title:
        return None
    title_norm = _norm(title)
    if "[cfg]" not in title_norm:
        return None

    # [CFG] HORARIO HH:MM-HH:MM  (space optional, separator: hyphen or en-dash).
    # A valid schedule wins over a «cerrado»/«vacaciones» note in the same title.
    _pat = r"horario\s*(\d{1,2}:\d{2})\s*[-\u2013]\s*(\d{1,2}:\d{2})"
    match = re.search(_pat, title_norm)
    if match:
        start, end = match.group(1), match.group(2)
        if _valid_hhmm(start) and _valid_hhmm(end, end_of_day=True):
            return {"type": "horario", "start": start, "end": end}
        # An impossible time closes only that day; the title may hold free text, so
        # only the matched times are logged.
        log.warning(
            "[CFG] HORARIO con hora no válida (%s-%s): el día se trata como cerrado", start, end
        )
        return {"type": "cerrado"}

    if "cerrado" in title_norm:
        return {"type": "cerrado"}
    if "vacaciones" in title_norm:
        return {"type": "vacaciones"}

    return None


def _valid_hhmm(value: str, *, end_of_day: bool = False) -> bool:
    """'HH:MM' with hour 0-23 and minute 0-59; as a closing time, '24:00' is midnight."""
    hour, minute = (int(part) for part in value.split(":"))
    if end_of_day and (hour, minute) == (24, 0):
        return True
    return hour <= 23 and minute <= 59


def parse_service_title(
    title: str | None, services: Mapping[str, str]
) -> tuple[str | None, str | None]:
    """
    Parse service key from a Google Calendar event title.

    Expected format: '<Servicio> - <Nombre>'
    Separator may be ' - ' (hyphen) or ' – ' (em-dash).

    Returns (key, nombre_original) where key is one of the keys in `SERVICIOS`,
    or (None, None) if the title does not match any known service.

    The right part (nombre) is returned as-is from the ORIGINAL title,
    preserving original casing and accents.
    """
    if not title:
        return (None, None)

    # Normalise em-dash to ASCII hyphen in a copy so we can split reliably,
    # but keep the original for extracting the right part.
    normalised_title = title.replace("–", "-").replace("—", "-")

    # Split on first ' - ' (with surrounding spaces)
    if " - " not in normalised_title:
        return (None, None)

    left_orig, _, right_orig = normalised_title.partition(" - ")
    # right_orig corresponds to the same position in the original title
    prefix_len = len(left_orig) + 3  # len(' - ') == 3
    right_part = title[prefix_len:]

    left_norm = _norm(left_orig)

    candidates = []
    for key, svc in services.items():
        candidates.append((_norm(svc), key))
        candidates.append((_norm(key.replace("_", " ")), key))
    candidates = [(pat, key) for pat, key in candidates if pat]
    candidates.sort(key=lambda t: -len(t[0]))

    for pattern, key in candidates:
        if pattern in left_norm:
            return (key, right_part.strip())

    return (None, None)


def set_field(description: str | None, key: str, value: str) -> str:
    """
    Set or update a field in event description.
    Removes ALL existing occurrences of the key (handles accidental duplicates),
    then appends the new key: value line.
    key should be like 'Estado', 'Recordatorio', etc.
    """
    if not description:
        description = ""
    # Strip every existing line for this key (case-insensitive, incl. trailing newline)
    pattern = re.compile(rf"^{re.escape(key)}\s*:.*\n?", re.IGNORECASE | re.MULTILINE)
    cleaned = pattern.sub("", description).rstrip("\n")
    new_line = f"{key}: {value}"
    return (cleaned + "\n" + new_line) if cleaned else new_line
