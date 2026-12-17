"""`tenants`: la lista de negocios y la ficha de cada uno, como la pantalla Clientes."""

from typing import Any

from django.utils import timezone
from pydantic import Field

from autobot.mcp.tool import Arguments, Tool
from autobot.panel.errors import ApiError
from autobot.panel.services import tenants as service
from autobot.panel.services.overview import tenant_rows

VERSIONS = 20


class TenantsArguments(Arguments):
    slug: str | None = None
    version: int | None = Field(default=None, ge=1)


def tenants(arguments: TenantsArguments) -> dict[str, Any]:
    slug = arguments.slug
    if slug is None:
        if arguments.version is not None:
            raise ApiError("bad_request", "`version` necesita `slug`.", 400)
        return {"tenants": [row.model_dump(mode="json") for row in tenant_rows(timezone.now())]}
    if arguments.version is not None:
        return service.tenant_version(slug, arguments.version).model_dump(mode="json")
    detail = service.tenant_detail(slug)
    # Un demo no tiene canal ni, por tanto, secretos.
    secrets = None
    if detail.channel_type is not None:
        secrets = service.tenant_secrets(slug).model_dump(mode="json")
    # El documento va al final: si hay que recortar, se pierde él, que se puede pedir con
    # `version`, y no la salud, las alertas ni las cifras de la ficha.
    return {
        "checklist": [item.model_dump(mode="json") for item in service.tenant_checklist(slug)],
        "secrets": secrets,
        "versions": [
            row.model_dump(mode="json") for row in service.tenant_versions(slug, limit=VERSIONS)
        ],
        "detail": detail.model_dump(mode="json", exclude={"document"}),
        "document": detail.document,
    }


TOOLS = [
    Tool(
        name="tenants",
        description=(
            "Negocios de la plataforma. Sin argumentos, la lista con estado, salud y cifras"
            " del mes. Con `slug`, su ficha (con el documento de configuración), checklist de"
            " activación, qué secretos están puestos (nunca su valor) y las últimas 20"
            " versiones. Con `slug` y `version`, el documento de esa versión."
        ),
        arguments=TenantsArguments,
        run=tenants,
    )
]
