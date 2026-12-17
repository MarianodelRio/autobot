"""`incidents`: la pantalla Incidencias (ADR-031): abiertas, historial y casos."""

from typing import Any, Literal
from uuid import UUID

from autobot.mcp.tool import Arguments, Tool
from autobot.ops.models import OpsAlert
from autobot.panel.errors import ApiError
from autobot.panel.services import incidents as service

# Menos que las 50 del panel: una página recortada perdería filas que el cursor ya salta.
CLOSED = 20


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
        page = service.closed_page(cursor=arguments.cursor, limit=CLOSED)
        return page.model_dump(mode="json")
    if arguments.cursor:
        raise ApiError(
            "bad_request", "`cursor` solo vale con `state: closed` o `incident_id`.", 400
        )
    # Sin los casos (se piden con `incident_id`) y con los recuentos delante: con la
    # vista previa de cada una, pocas incidencias ya pasarían del recorte.
    found = service.open_list()
    return {
        "total": found.total,
        "by_severity": found.by_severity.model_dump(mode="json"),
        "items": [
            item.model_dump(mode="json", exclude={"cases", "cases_next_cursor"})
            for item in found.items
        ],
    }


TOOLS = [
    Tool(
        name="incidents",
        description=(
            "Incidencias de la plataforma. Por defecto (`state: open`), todas las abiertas,"
            " sin sus casos; con `state: closed`, el historial y cómo se cerró cada una, de"
            " 20 en 20; con `incident_id`, los casos de esa incidencia (manda sobre `state`)."
            " `cursor`: el `next_cursor` de la respuesta anterior."
        ),
        arguments=IncidentsArguments,
        run=incidents,
    )
]
