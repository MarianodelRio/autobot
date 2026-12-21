"""Lo que declara cada herramienta del MCP. Cada módulo de `autobot.mcp.tools` expone
una lista `TOOLS`."""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

# `auth_user.id` del token de la llamada en curso; lo fija el servidor. Para las
# herramientas que auditan quién las usa.
caller: ContextVar[int] = ContextVar("mcp_caller")


class Arguments(BaseModel):
    """Base de los argumentos de una herramienta: sin argumentos desconocidos."""

    model_config = ConfigDict(extra="forbid")


class QuotingError(Exception):
    """Un error de herramienta cuyo mensaje puede citar datos (lo escrito por terceros):
    el servidor lo entrega dentro del bloque de datos."""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str  # en español y comprensible por sí sola
    arguments: type[Arguments]
    run: Callable[[Any], Any]  # recibe `arguments` validado; devuelve datos serializables
