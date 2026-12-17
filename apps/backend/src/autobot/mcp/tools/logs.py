"""`logs`: la pantalla Logs (`query_logs` sobre VictoriaLogs) para el agente."""

import re
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from django.utils import timezone
from pydantic import Field, field_validator

from autobot.mcp.tool import Arguments, Tool
from autobot.panel.errors import ApiError
from autobot.panel.services.logs import LogFilters, prepare, query_logs
from autobot.tenancy.models import Tenant

DEFAULT_LINES = 100
MAX_LINES = 1000
RELATIVE = re.compile(r"(\d{1,4})([mhd])")
UNITS = {"m": "minutes", "h": "hours", "d": "days"}
ADMITTED = "un tiempo atrás como 30m, 2h o 7d, o una fecha ISO con zona (2026-01-31T10:00:00Z)"


class LogsArguments(Arguments):
    tenant: str | None = None
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] | None = None
    service: str | None = None
    q: str | None = None
    event_id: str | None = None
    job: str | None = None
    since: str | None = None
    until: str | None = None
    limit: int = Field(default=DEFAULT_LINES, ge=1, le=MAX_LINES)

    @field_validator("level", mode="before")
    @classmethod
    def _upper(cls, value: Any) -> Any:
        return value.upper() if isinstance(value, str) else value


def _moment(name: str, value: str, now: datetime) -> datetime:
    relative = RELATIVE.fullmatch(value)
    if relative is not None:
        return now - timedelta(**{UNITS[relative[2]]: int(relative[1])})
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        moment = None
    # Fuera de estos años las cuentas con fechas desbordan.
    if moment is None or not 2000 <= moment.year < 9999:
        raise ApiError("bad_request", f"`{name}` no válido: usa {ADMITTED}.", 400)
    if moment.utcoffset() is None:
        raise ApiError("bad_request", f"A `{name}` le falta la zona: usa {ADMITTED}.", 400)
    return moment


def logs(arguments: LogsArguments) -> dict[str, Any]:
    tenant = arguments.tenant or ""
    if tenant and not Tenant.objects.using("owner").filter(slug=tenant).exists():
        # Por id se admite aunque el negocio ya no exista: sus líneas siguen ahí.
        try:
            tenant = str(UUID(tenant))  # minúsculas y con guiones, como en los logs
        except ValueError:
            raise ApiError("not_found", f"No existe el negocio «{tenant}».", 404) from None
    now = timezone.now()
    end = now if arguments.until is None else _moment("until", arguments.until, now)
    start = (
        end - timedelta(hours=1)
        if arguments.since is None
        else _moment("since", arguments.since, now)
    )
    filters = LogFilters(
        tenant=tenant,
        level=arguments.level or "",
        service=arguments.service or "",
        q=arguments.q or "",
        event_id=arguments.event_id or "",
        job=arguments.job or "",
        start=start,
        end=end,
        limit=arguments.limit,
    )
    prepared, _ = prepare(filters)
    found = query_logs(filters)
    assert prepared.start is not None and prepared.end is not None
    # Un rango entero ya caducado: se enseña el pedido, no el límite de retención.
    shown = filters if prepared.start > prepared.end else prepared
    assert shown.start is not None and shown.end is not None
    # Los avisos van primero: si el texto se recorta, se pierden las líneas más antiguas.
    return {
        "clipped": found.clipped,
        "truncated": found.truncated,
        "from": shown.start.isoformat(),
        "to": shown.end.isoformat(),
        "items": [_line(item) for item in found.items],
    }


def _line(item: dict[str, Any]) -> dict[str, Any]:
    """Sin lo que VictoriaLogs añade de suyo ni los campos vacíos."""
    return {
        key: value for key, value in item.items() if value != "" and not key.startswith("_stream")
    }


TOOLS = [
    Tool(
        name="logs",
        description=(
            "Líneas de log de la plataforma (VictoriaLogs), de la más nueva a la más antigua."
            " Filtros, todos opcionales: `tenant` (slug o id del negocio), `level` (DEBUG,"
            " INFO, WARNING, ERROR o CRITICAL; solo ese nivel), `service` (web, web-panel,"
            " worker-inbound…), `q` (palabra o frase del mensaje), `event_id` y `job`."
            f" `since` y `until`: {ADMITTED}; por defecto, la última hora. `limit`: 100 líneas"
            " por defecto, 1.000 como máximo. `clipped`: el rango pedido empezaba antes de lo"
            " que se conserva (31 días). `truncated`: hay más líneas; acota el rango o los filtros."
        ),
        arguments=LogsArguments,
        run=logs,
    )
]
