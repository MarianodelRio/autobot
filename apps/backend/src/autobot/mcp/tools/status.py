"""`status`: la salud de la plataforma, como las pantallas Resumen y Sistema del panel."""

from typing import Any

from autobot.mcp.tool import Arguments, Tool
from autobot.panel.services.overview import build_overview
from autobot.panel.services.system import build_system


class NoArguments(Arguments):
    pass


def status(arguments: NoArguments) -> dict[str, Any]:
    # Sin la serie de muestras ni los despliegues (`deployment`), y sin la lista de
    # negocios (`tenants`): alargarían el resultado hasta recortarlo.
    return {
        "overview": build_overview().model_dump(mode="json", exclude={"tenant_rows"}),
        "system": build_system().model_dump(mode="json", exclude={"samples", "deploys"}),
    }


TOOLS = [
    Tool(
        name="status",
        description=(
            "Salud de la plataforma ahora: nivel y problemas, recuento de negocios, cifras del"
            " mes, incidencias abiertas, alertas recientes, máquina, base de datos, colas,"
            " backup, certificado TLS, flujo de mensajes, integraciones y contenedores."
        ),
        arguments=NoArguments,
        run=status,
    )
]
