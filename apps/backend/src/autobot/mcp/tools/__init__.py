"""Registro de herramientas sin fichero compartido: se recorren los módulos de este
paquete y se lee la lista `TOOLS` de cada uno."""

import importlib
import pkgutil

from autobot.mcp.tool import Tool


def load() -> dict[str, Tool]:
    found: dict[str, Tool] = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda item: item.name):
        if info.name.startswith("_"):
            continue
        for tool in importlib.import_module(f"{__name__}.{info.name}").TOOLS:
            if tool.name in found:
                raise ValueError(f"herramienta repetida: {tool.name}")
            found[tool.name] = tool
    return found
