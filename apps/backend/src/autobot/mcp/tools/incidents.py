"""`incidents`: la pantalla Incidencias (ADR-031): abiertas, historial y casos."""

from typing import Any, Literal
from uuid import UUID

from autobot.mcp.tool import Arguments, Tool
from autobot.ops.models import OpsAlert
from autobot.panel.errors import ApiError
from autobot.panel.services import incidents as service


class IncidentsArguments(Arguments):
    state: Literal["open", "closed"] = "open"
    incident_id: UUID | None = None
    cursor: str = ""


def incidents(arguments: IncidentsArguments) -> dict[str, Any]:
    if arguments.incident_id is not None:
        alert = OpsAlert.objects.using("owner").filter(pk=arguments.incident_id).first()
        if alert is None:
            raise ApiError("not_found", "No existe la incidencia.", 404)
        return service.case_page(alert, cursor=arguments.cursor).model_dump(mode="json")
    if arguments.state == "closed":
        return service.closed_page(cursor=arguments.cursor).model_dump(mode="json")
    if arguments.cursor:
        raise ApiError(
            "bad_request", "`cursor` solo vale con `state: closed` o `incident_id`.", 400
        )
    return service.open_list().model_dump(mode="json")


TOOLS = [
    Tool(
        name="incidents",
        description=(
            "Incidencias de la plataforma. Por defecto (`state: open`), las abiertas, cada una"
            " con hasta 20 casos; con `state: closed`, el historial y cómo se cerró cada una;"
            " con `incident_id`, los casos de esa incidencia (manda sobre `state`). `cursor`:"
            " el `next_cursor` o `cases_next_cursor` de la respuesta anterior."
        ),
        arguments=IncidentsArguments,
        run=incidents,
    )
]
