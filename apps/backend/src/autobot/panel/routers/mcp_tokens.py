"""Tokens de operador del MCP (ADR-034): listar, crear (con TOTP reciente) y revocar."""

from datetime import datetime
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from ninja import Field, Router, Schema

from autobot.mcp import tokens
from autobot.ops import audit
from autobot.ops.models import McpToken
from autobot.panel.errors import ApiError
from autobot.panel.stepup import require_recent_reauth

router = Router(tags=["mcp"])


class McpTokenOut(Schema):
    id: UUID
    name: str
    username: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None


class McpTokenIn(Schema):
    name: str = Field(min_length=1, max_length=80)
    ttl: tokens.Ttl


class McpTokenCreatedOut(McpTokenOut):
    token: str


def _out(row: McpToken, username: str) -> McpTokenOut:
    return McpTokenOut(
        id=row.id,
        name=row.name,
        username=username,
        created_at=row.created_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        last_used_at=row.last_used_at,
    )


@router.get("/mcp-tokens", response=list[McpTokenOut])
def list_tokens(request: HttpRequest) -> list[McpTokenOut]:
    users = dict(get_user_model().objects.using("owner").values_list("pk", "username"))
    rows = McpToken.objects.using("owner").order_by("-created_at", "-id")[:100]
    return [_out(row, users.get(row.user_id, "")) for row in rows]


@router.post("/mcp-tokens", response=McpTokenCreatedOut)
@require_recent_reauth()
def create_token(
    request: HttpRequest, response: HttpResponse, payload: McpTokenIn
) -> McpTokenCreatedOut:
    user_id = request.user.pk
    assert user_id is not None  # PanelAuth
    username = request.user.get_username()
    with transaction.atomic(using="owner"):  # sin auditoría no hay credencial
        row, token = tokens.create(user_id=user_id, name=payload.name, ttl=payload.ttl)
        audit.record(
            actor=username,
            action="mcp_token.create",
            summary=f"Token del MCP creado: {row.name}",
            target_type="mcp_token",
            target_id=str(row.id),
            details={"ttl": payload.ttl},
        )
    response["Cache-Control"] = "no-store"
    return McpTokenCreatedOut(**_out(row, username).model_dump(), token=token)


@router.post("/mcp-tokens/{token_id}/revoke", response=McpTokenOut)
def revoke_token(request: HttpRequest, token_id: UUID) -> McpTokenOut:
    row = McpToken.objects.using("owner").filter(pk=token_id).first()
    if row is None:
        raise ApiError("not_found", "No existe ese token.", 404)
    with transaction.atomic(using="owner"):
        if tokens.revoke(row.id):
            audit.record(
                actor=request.user.get_username(),
                action="mcp_token.revoke",
                summary=f"Token del MCP revocado: {row.name}",
                target_type="mcp_token",
                target_id=str(row.id),
            )
    row.refresh_from_db(using="owner")
    users = get_user_model().objects.using("owner")
    username = users.filter(pk=row.user_id).values_list("username", flat=True).first()
    return _out(row, username or "")
