"""Keyset (cursor) pagination shared by the panel lists.

The cursor is the opaque `(timestamp, id)` of the last row served; the next page starts
strictly after it in `(field desc, id desc)` order, so a row is never repeated nor
skipped however many rows arrive meanwhile, and the cost of a page does not grow with its
depth (an OFFSET would read and discard every earlier row). Back every list that uses it
with an index on `(field, id)` or, per tenant, `(tenant, field)`.
"""

import base64
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from django.db.models import Q
from django.utils.dateparse import parse_datetime

from autobot.panel.errors import ApiError

DEFAULT_LIMIT = 50
MAX_LIMIT = 100


def encode_token(data: dict[str, Any]) -> str:
    """An opaque token: the JSON of `data` in unpadded base64url."""
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def decode_token[T](token: str, message: str, build: Callable[[Any], T]) -> T:
    """`build` applied to what `encode_token` packed; any malformed token is a 400."""
    try:
        return build(
            json.loads(
                base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            )
        )
    except ValueError, TypeError, KeyError, OverflowError, AttributeError:
        raise ApiError("bad_request", message, 400) from None


def aware(value: Any) -> datetime:
    """An ISO timestamp with its offset, or ValueError."""
    at = parse_datetime(value)
    if at is None or at.utcoffset() is None:
        raise ValueError
    return at


def position(cursor: str, *, numeric: bool = False) -> tuple[datetime, Any]:
    return decode_token(
        cursor,
        "Cursor no válido.",
        lambda data: (aware(data["at"]), int(data["id"]) if numeric else UUID(data["id"])),
    )


def page(
    qs: Any, *, field: str, cursor: str, limit: int, numeric: bool = False
) -> tuple[list[Any], str | None]:
    limit = max(1, min(limit, MAX_LIMIT))
    if cursor:
        at, id = position(cursor, numeric=numeric)
        qs = qs.filter(Q(**{field + "__lt": at}) | Q(**{field: at, "id__lt": id}))
    rows = list(qs.order_by("-" + field, "-id")[: limit + 1])
    items = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = items[-1]
        next_cursor = encode_token({"at": getattr(last, field).isoformat(), "id": str(last.pk)})
    return items, next_cursor
