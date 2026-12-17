"""Lo que declara cada herramienta del MCP. Cada módulo de `autobot.mcp.tools` expone
una lista `TOOLS`."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict


class Arguments(BaseModel):
    """Base de los argumentos de una herramienta: sin argumentos desconocidos."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class Tool:
    name: str
    description: str  # en español y comprensible por sí sola
    arguments: type[Arguments]
    run: Callable[[Any], Any]  # recibe `arguments` validado; devuelve datos serializables
