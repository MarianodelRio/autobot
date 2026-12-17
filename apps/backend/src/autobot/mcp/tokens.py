"""Tokens de operador del MCP: se generan una vez, en la base solo queda su SHA-256."""

import hashlib
import secrets
from datetime import timedelta
from typing import Literal
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from autobot.ops.models import McpToken

PREFIX = "abmcp_"
Ttl = Literal["12h", "7d", "30d"]
TTLS: dict[Ttl, timedelta] = {
    "12h": timedelta(hours=12),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
USED_EVERY = timedelta(minutes=1)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create(*, user_id: int, name: str, ttl: Ttl) -> tuple[McpToken, str]:
    """La fila y el token completo, que no se puede recuperar después."""
    token = PREFIX + secrets.token_urlsafe(32)
    now = timezone.now()
    row = McpToken.objects.using("owner").create(
        name=name,
        token_hash=_hash(token),
        user_id=user_id,
        created_at=now,
        expires_at=now + TTLS[ttl],
    )
    return row, token


def authenticate(token: str) -> McpToken | None:
    """La credencial vigente de `token`, de un usuario del panel activo; anota su uso
    como mucho una vez por minuto."""
    if not token.startswith(PREFIX):
        return None
    now = timezone.now()
    row = (
        McpToken.objects.using("owner")
        .filter(token_hash=_hash(token), revoked_at=None, expires_at__gt=now)
        .first()
    )
    if row is None:
        return None
    users = get_user_model().objects.using("owner")
    if not users.filter(pk=row.user_id, is_active=True, is_staff=True).exists():
        return None
    McpToken.objects.using("owner").filter(
        Q(last_used_at=None) | Q(last_used_at__lt=now - USED_EVERY), pk=row.pk
    ).update(last_used_at=now)
    return row


def revoke(token_id: UUID) -> bool:
    """`True` si estaba sin revocar."""
    pending = McpToken.objects.using("owner").filter(pk=token_id, revoked_at=None)
    return pending.update(revoked_at=timezone.now()) == 1


def revoke_all(user_id: int) -> int:
    pending = McpToken.objects.using("owner").filter(user_id=user_id, revoked_at=None)
    return pending.update(revoked_at=timezone.now())
