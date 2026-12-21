"""Lo que protege al bot y al panel de una llamada MCP: huecos, límites en la base de
datos y negativa durante un despliegue o una restauración."""

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from django.conf import settings
from django.db import DatabaseError, connections

from autobot.ops import containers
from autobot.tenancy.tx import request_db_limits

log = logging.getLogger(__name__)

MAX_CONCURRENT = 2
WAIT_S = 5.0
STATEMENT_TIMEOUT = "5s"
LOCK_TIMEOUT = "1s"
MAINTENANCE = {"deploy": "un despliegue", "restore": "una restauración"}

_slots = threading.BoundedSemaphore(MAX_CONCURRENT)


class Refused(Exception):
    """La herramienta no se ejecuta; el mensaje se enseña al agente."""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


def check_maintenance(now: datetime) -> str | None:
    """Se niega si `containers.json` vigente marca mantenimiento. Devuelve un aviso para
    la cabecera si no se puede saber. De mejor esfuerzo: el fichero se escribe cada minuto."""
    snapshot = containers.read_snapshot(settings.OPS_STATE_DIR)
    if snapshot is None:
        return "sin estado de contenedores"
    if now - snapshot.generated_at > containers.STALE_AFTER:
        return "estado de contenedores caducado"
    if snapshot.maintenance:
        what = MAINTENANCE.get(snapshot.maintenance, "un mantenimiento")
        raise Refused(f"Hay {what} en curso: vuelve a intentarlo en unos minutos.")
    return None


@contextmanager
def slot() -> Iterator[None]:
    if not _slots.acquire(timeout=WAIT_S):
        raise Refused("Ya hay dos herramientas ejecutándose: vuelve a intentarlo en un momento.")
    try:
        yield
    finally:
        _slots.release()


@contextmanager
def db_limits() -> Iterator[None]:
    """5 s por sentencia y 1 s de bloqueo: `tenant_tx` los toma de `request_db_limits`, y
    las conexiones `owner` y `default` llevan un `SET` que se deshace al salir. Sin
    transacción alrededor: rompería `tenant_tx`."""
    token = request_db_limits.set((STATEMENT_TIMEOUT, LOCK_TIMEOUT))
    try:
        for alias in ("default", "owner"):
            with connections[alias].cursor() as cursor:
                cursor.execute(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'")
                cursor.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
        yield
    finally:
        request_db_limits.reset(token)
        for alias in ("default", "owner"):
            _reset(alias)


def _reset(alias: str) -> None:
    connection = connections[alias]
    if connection.connection is None:
        return
    try:
        with connection.cursor() as cursor:
            cursor.execute("RESET statement_timeout")
            cursor.execute("RESET lock_timeout")
    except DatabaseError:
        # Mejor perder la conexión que dejarla limitada para otra petición.
        log.warning("mcp: no se pudieron deshacer los límites de %s", alias, exc_info=True)
        connection.close()
