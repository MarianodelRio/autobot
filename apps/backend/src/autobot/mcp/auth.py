"""Autenticación del MCP: solo `Authorization: Bearer`; la sesión del panel no cuenta."""

from django.http import HttpRequest

from autobot.mcp import tokens
from autobot.ops.models import McpToken


def credential(request: HttpRequest) -> McpToken | None:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return tokens.authenticate(token.strip())
