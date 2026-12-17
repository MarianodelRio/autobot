"""La ruta del MCP. Es lo único que importa `config.urls`: el servidor y sus herramientas
se cargan con la primera petición autenticada, y si fallan no arrastran al resto.
El 404 del borde público y el 503 sin alias `owner` los da `PanelGateMiddleware`."""

import importlib
import logging

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from autobot.mcp import auth

log = logging.getLogger(__name__)


@csrf_exempt  # se autentica con una cabecera, nunca con la cookie
def mcp(request: HttpRequest) -> HttpResponse:
    if "Origin" in request.headers:  # un navegador no tiene nada que hacer aquí
        return HttpResponse(status=403)
    credential = auth.credential(request)
    if credential is None:
        return JsonResponse(
            {"message": "Token no válido, caducado o revocado: genera otro en la pestaña MCP."},
            status=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        server = importlib.import_module("autobot.mcp.server")
    except Exception:
        log.exception("mcp: no se pudo cargar el servidor")
        return HttpResponse(status=503)
    response: HttpResponse = server.handle(request, credential)
    return response
