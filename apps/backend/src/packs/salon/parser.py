# utils/parser.py
"""
Robust parser for Google Calendar event descriptions.
All functions: case insensitive, tolerant of spaces, never raise exceptions.
"""

import logging
import re
from collections.abc import Mapping

from core.dates import minutes_of
from core.phone import description_phone
from core.text import fold as _norm
from core.text import strip_html as _strip_html

log = logging.getLogger(__name__)


def parse_name(text: str | None) -> str | None:
    """Extract name from 'Nombre: ...' field."""
    if not text:
        return None
    text = _strip_html(text)
    match = re.search(r"nombre\s*:\s*(.+)", text, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return None


def parse_phone(text: str | None) -> str | None:
    """
    Extract phone number from 'Telefono:' field.
    Returns None if the stripped digit count is outside 7–15 (E.164 range).
    """
    return description_phone(text)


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


_TIME_PAIR = re.compile(r"(\d{1,2}:\d{2})\s*[-\u2013\u2014]\s*(\d{1,2}:\d{2})")


def parse_cfg(title: str | None) -> tuple[str, tuple[tuple[str, str], ...]] | None:
    """
    Parse [CFG] event titles.
    Returns ('hours', (('HH:MM', 'HH:MM'), ...)) for one or more valid ranges (a split
    schedule like '10:00-14:00, 17:00-20:00' gives more than one), or ('closed', ()) for
    [CFG] CERRADO/VACACIONES, or when every range of a [CFG] HORARIO is invalid (the day
    is treated as closed, without reopening the normal schedule). When a title mixes
    valid and invalid ranges, the valid ones are kept and the rest discarded.
    A valid schedule wins over a «cerrado»/«vacaciones» note in the same title.
    Tolerant of: accents, extra spaces, hyphen/en-dash/em-dash, no space before time.
    """
    if not title:
        return None
    title_norm = _norm(title)
    if "[cfg]" not in title_norm:
        return None

    idx = title_norm.find("horario")
    if idx != -1:
        pairs = _TIME_PAIR.findall(title_norm[idx + len("horario") :])
        if pairs:
            valid = tuple((start, end) for start, end in pairs if _valid_range(start, end))
            if valid:
                if len(valid) < len(pairs):
                    log.warning(
                        "[CFG] HORARIO con algún tramo no válido: se descartan los"
                        " tramos inválidos y se conservan los válidos"
                    )
                return ("hours", valid)
            # An impossible time closes only that day; the title may hold free text, so
            # the warning never includes it.
            log.warning("[CFG] HORARIO con hora no válida: el día se trata como cerrado")
            return ("closed", ())

    if "cerrado" in title_norm:
        return ("closed", ())
    if "vacaciones" in title_norm:
        return ("closed", ())

    return None


def _valid_hhmm(value: str, *, end_of_day: bool = False) -> bool:
    """'HH:MM' with hour 0-23 and minute 0-59; as a closing time, '24:00' is midnight."""
    hour, minute = (int(part) for part in value.split(":"))
    if end_of_day and (hour, minute) == (24, 0):
        return True
    return hour <= 23 and minute <= 59


def _valid_range(start: str, end: str) -> bool:
    """A range is valid when both times are valid and it starts before it ends."""
    if not (_valid_hhmm(start) and _valid_hhmm(end, end_of_day=True)):
        return False
    return minutes_of(start) < minutes_of(end)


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

    left_orig, _, _ = normalised_title.partition(" - ")
    # the right part sits at the same position in the original title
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
