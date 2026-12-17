"""`schema`: qué tablas hay, sus columnas y relaciones, y cuáles se leen con `sql`."""

from typing import Any

from autobot.db.grants import SENSITIVE_TABLES
from autobot.mcp.tool import Arguments, Tool
from autobot.panel.errors import ApiError
from autobot.panel.services import catalog


class SchemaArguments(Arguments):
    table: str | None = None


def _summary(table: dict[str, Any]) -> dict[str, Any]:
    keys = ("name", "group", "description", "rls", "row_count", "approx")
    return {
        **{key: table[key] for key in keys},
        "readable": table["name"] not in SENSITIVE_TABLES,
    }


def _detail(table: dict[str, Any]) -> dict[str, Any]:
    # Sin la marca `hidden` del catálogo: es de la vista previa del panel, `sql` sí lee esas
    # columnas en las tablas que `fp_readonly` puede leer.
    keys = ("name", "type", "nullable", "primary_key", "description")
    return {
        **_summary(table),
        "written_by": table["written_by"],
        "retention": table["retention"],
        "columns": [{key: column[key] for key in keys} for column in table["columns"]],
        "outgoing": table["outgoing"],
        "incoming": table["incoming"],
    }


def schema(arguments: SchemaArguments) -> dict[str, Any]:
    # `table_list` y no `table_detail`, que devuelve filas de muestra.
    tables = catalog.table_list()
    if arguments.table is None:
        return {"tables": [_summary(table) for table in tables]}
    for table in tables:
        if table["name"] == arguments.table:
            return _detail(table)
    raise ApiError("not_found", f"No existe la tabla «{arguments.table}».", 404)


TOOLS = [
    Tool(
        name="schema",
        description=(
            "Esquema de la base de datos. Sin `table`, las tablas con su descripción, filas y"
            " si `sql` las puede leer (`readable`); con `table`, sus columnas y relaciones."
            " No devuelve filas. Úsalo antes de escribir una consulta."
        ),
        arguments=SchemaArguments,
        run=schema,
    )
]
