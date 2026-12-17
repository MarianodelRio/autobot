"""`deployment`: qué hay desplegado en producción y si todo corre lo mismo."""

from typing import Any

from django.conf import settings
from django.db import connections
from django.utils import timezone

from autobot.mcp.tool import Arguments, Tool
from autobot.ops.system import read_deploys
from autobot.panel.services.system import build_config_state, build_containers

DEPLOYS = 20
# Por número y no por fecha: Django anota una migración compactada al final, después de
# las posteriores a ella.
LAST_MIGRATIONS = (
    "SELECT DISTINCT ON (app) app, name, applied FROM django_migrations ORDER BY app, name DESC"
)


class NoArguments(Arguments):
    pass


def _migrations() -> list[dict[str, Any]]:
    with connections["owner"].cursor() as cursor:
        cursor.execute(LAST_MIGRATIONS)
        return [
            {"app": app, "name": name, "applied": applied.isoformat()}
            for app, name, applied in cursor.fetchall()
        ]


def deployment(arguments: NoArguments) -> dict[str, Any]:
    newest_first = read_deploys(settings.OPS_STATE_DIR, DEPLOYS)[::-1]
    return {
        "release": settings.RELEASE_SHA,
        "deploys": newest_first,
        "containers": build_containers(timezone.now()).model_dump(mode="json"),
        "migrations": _migrations(),
        "config": build_config_state().model_dump(mode="json"),
    }


TOOLS = [
    Tool(
        name="deployment",
        description=(
            "Qué está desplegado: release en ejecución, últimos 20 despliegues (del más nuevo"
            " al más antiguo), cada contenedor con si su imagen coincide con la release,"
            " última migración aplicada de cada app y revisión de configuración cargada por"
            " cada proceso. Empieza por aquí."
        ),
        arguments=NoArguments,
        run=deployment,
    )
]
