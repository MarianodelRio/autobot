"""`sql`: la consola SQL del panel (`query.run`, rol `fp_readonly`) para el agente."""

from typing import Any

from django.contrib.auth import get_user_model
from pydantic import Field

from autobot.mcp.tool import Arguments, QuotingError, Tool, caller
from autobot.ops.models import AuditEvent
from autobot.panel.errors import ApiError
from autobot.panel.services import query as console
from autobot.tenancy.models import Tenant

DEFAULT_ROWS = 200
MAX_ACTOR = AuditEvent._meta.get_field("actor").max_length


class SqlArguments(Arguments):
    query: str
    tenant: str | None = None
    max_rows: int = Field(default=DEFAULT_ROWS, ge=1, le=console.MAX_ROWS)


def sql(arguments: SqlArguments) -> dict[str, Any]:
    user = get_user_model().objects.db_manager("owner").get(pk=caller.get())
    tenant_id = None
    if arguments.tenant is not None:
        tenant = Tenant.objects.using("owner").filter(slug=arguments.tenant).first()
        if tenant is None:
            raise ApiError("not_found", f"No existe el negocio «{arguments.tenant}».", 404)
        tenant_id = tenant.id
    # Sin transacción alrededor: la auditoría de `query.run` se desharía con ella.
    actor = f"mcp:{user.get_username()}"[:MAX_ACTOR]
    try:
        result = console.run(arguments.query, tenant_id=tenant_id, actor=actor)
    except ApiError as error:
        # El mensaje de PostgreSQL puede citar valores de las filas.
        raise QuotingError(error.message) from None
    # `truncated` va primero: si el texto se recorta, el aviso de filas no se pierde.
    return {
        "truncated": result.truncated or len(result.rows) > arguments.max_rows,
        "columns": [{"name": column.name, "type": column.type} for column in result.columns],
        "rows": result.rows[: arguments.max_rows],
    }


TOOLS = [
    Tool(
        name="sql",
        description=(
            "Ejecuta un único SELECT (también WITH … SELECT o VALUES) de PostgreSQL en solo"
            " lectura, con 10 s de límite; queda auditado. `tenant` es el slug de un negocio"
            " para ver solo sus filas (una comodidad, no una barrera); sin él se ven todos."
            " `max_rows`: 200 por defecto, 1.000 como máximo. Las tablas sensibles no se pueden"
            " leer; mira antes `schema`. `truncated`: faltan filas, o se cortó una celda de más"
            " de 10.000 caracteres."
        ),
        arguments=SqlArguments,
        run=sql,
    )
]
