"""Integración de extremo a extremo de `worker-owner` y la cola `owner_changes`
(ADR-035, AC-10, AC-11, C-05, C-06).

Comprueba que:
- Encolar un `apply` o un `revert` desde `autobot.owner.requests` corre como `fp_app`
  sin abrir la conexión `"owner"` ni importar `owner.actions`/`tenancy.store`, y el
  trabajo en `procrastinate_jobs` solo lleva `request_id` (AC-10, C-05).
- `worker-owner` procesa la cola `owner_changes` usando `"owner"`, actualiza el dataset
  y deja la petición `done` tanto en `apply` como en `revert` (AC-10).
- Dos peticiones del mismo negocio pendientes a la vez, incluso con `concurrency=4`, se
  serializan por el candado `ownerchange:<tenant_id>` y nunca pierden cambios (AC-11, C-06).
- Idempotencia, rechazo de `revert` cruzado entre negocios y gestión de errores definitivos
  y transitorios."""

from __future__ import annotations

import ast
import json
import logging
import threading
import time
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from django.db import OperationalError, connections
from django.test.utils import CaptureQueriesContext
from procrastinate.contrib.django.django_connector import DjangoConnector

from autobot.owner import actions, requests, worker
from autobot.runtime import notifications
from autobot.runtime.jobs import OWNER_CHANGES, PROCESS_OWNER_CHANGE, app
from autobot.runtime.models import Notification, OwnerChangeRequest
from autobot.tenancy.models import OwnerBoundedChange, Tenant, TenantDatasetVersion
from autobot.tenancy.store import StoreError
from core.idem import IdemKeys
from core.pack import (
    OwnerAction,
    OwnerActionAnswers,
    OwnerActionConfirmStep,
    OwnerActionWrite,
    PackContext,
)
from core.testing.clock import FixedClock
from core.testing.harness import sample_tenant
from packs.bus import owner_actions as bus_owner_actions
from packs.bus.config import BusConfig
from packs.bus.datos import cargar as cargar_bus_datos
from packs.bus.pack import pack as bus_pack
from packs.registry import PACKS as REGISTERED
from tests.helpers.integration import tg_tenant
from tests.platform.tenancy.helpers import PACKS, TG_SECRETS, seed_db

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]

OWNER_SRC = Path(__file__).resolve().parents[3] / "src" / "autobot" / "owner"
BUS_TEMPLATE = Path(__file__).resolve().parents[3] / "src" / "packs" / "bus" / "template"


def _toy_apply(ctx: PackContext, answers: OwnerActionAnswers) -> OwnerActionWrite:
    assert answers.target is not None and answers.date is not None
    special_id = f"dueno-anular_pueblo-{answers.target.lower()}-{answers.date:%Y%m%d}"
    return OwnerActionWrite(
        dataset="horarios",
        path=f"especiales/{special_id}.yaml",
        content="resto: sin_servicio\n",
    )


# `worker-owner` recalcula la escritura desde el catálogo del pack: el pack `toy` necesita
# declarar la acción que usan estos tests, y `bus` la de «Anular por pueblo», hoy retirada
# de su menú.
TOY_WITH_ACTION = replace(
    PACKS["toy"],
    owner_actions=(
        OwnerAction(
            id="anular_pueblo",
            title="Anular pueblo",
            steps=(OwnerActionConfirmStep(label="¿Confirmas?"),),
            apply=_toy_apply,
        ),
    ),
)
BUS_WITH_ANULAR = replace(
    bus_pack, owner_actions=(*bus_pack.owner_actions, bus_owner_actions.ANULAR_POR_PUEBLO)
)


@pytest.fixture(autouse=True)
def packs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "packs.registry.PACKS",
        PACKS | REGISTERED | {"toy": TOY_WITH_ACTION, "bus": BUS_WITH_ANULAR},
    )


def seed(slug: str = "tg") -> Tenant:
    doc = tg_tenant(slug)
    seed_db(doc, datasets={slug: {"horarios": {"base.yaml": "linea: 1\n"}}})
    return Tenant.objects.using("owner").get(slug=slug)


def _bus_files() -> dict[str, str]:
    """El mismo dataset demo real de `bus` (`packs/bus/template`), para reproducir F1 con
    el pack real, no uno de juguete (AC-07)."""
    root = BUS_TEMPLATE / "datasets" / "timetable"
    return {
        str(p.relative_to(root).as_posix()): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def seed_bus(slug: str = "bustgac07") -> Tenant:
    doc = tg_tenant(
        slug,
        pack="bus",
        config={
            "business_name": "Autobuses de prueba",
            "contact_phone": "600000000",
            "start_menu_towns": ["Posadas"],
        },
    )
    seed_db(doc, secrets={slug: TG_SECRETS}, datasets={slug: {"timetable": _bus_files()}})
    return Tenant.objects.using("owner").get(slug=slug)


def _anular_pueblo_write(pueblo_id: str, fecha: date, motivo: str) -> OwnerActionWrite:
    """Construye el YAML real de «Anular por pueblo» (`packs/bus/owner_actions.py`) sobre
    el mismo dataset demo, sin tocar la base de datos."""
    datos = cargar_bus_datos(BUS_TEMPLATE / "datasets" / "timetable", ["Posadas", "Córdoba"])
    ctx = PackContext(
        tenant=sample_tenant(),
        config=BusConfig(
            business_name="Negocio de prueba",
            contact_phone="600000000",
            start_menu_towns=["Posadas"],
        ),
        data=datos,
        contact=None,
        state={},
        clock=FixedClock(datetime(2027, 1, 1, 9, tzinfo=UTC), sample_tenant().timezone),
        calendar=None,
        lock=lambda key: None,  # type: ignore[arg-type,return-value]
        idem=IdemKeys(None),
        log=logging.getLogger("packs.bus"),
    )
    return bus_owner_actions.anular_pueblo(ctx, pueblo_id, fecha, motivo)


def latest(tenant: Tenant, name: str = "horarios") -> TenantDatasetVersion:
    version = (
        TenantDatasetVersion.objects.using("owner")
        .filter(tenant=tenant, name=name)
        .order_by("-version")
        .first()
    )
    assert version is not None
    return version


def run_owner_worker(*, concurrency: int = 1) -> None:
    """Arranca un worker real de Procrastinate sobre `owner_changes` hasta vaciar los
    trabajos listos ahora (los reintentos programados en el futuro se dejan)."""
    assert isinstance(app.connector, DjangoConnector)
    for _ in range(30):
        with app.replace_connector(app.connector.get_worker_connector()) as worker_app:
            worker_app.run_worker(
                queues=[OWNER_CHANGES],
                concurrency=concurrency,
                wait=False,
                install_signal_handlers=False,
                listen_notify=False,
            )
        with connections["owner"].cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM procrastinate_jobs"
                " WHERE queue_name = %s AND status = 'todo'"
                " AND (scheduled_at IS NULL OR scheduled_at <= now())",
                [OWNER_CHANGES],
            )
            row = cursor.fetchone()
        if row is not None and row[0] == 0:
            return
    raise AssertionError("Quedaron trabajos pendientes en owner_changes")


def test_worker_owner_apply_and_revert_without_owner_connection_on_enqueue() -> None:
    """AC-10: encolar `apply` y `revert` nunca toca la conexión `"owner"`, el trabajo solo
    lleva el id, y `worker-owner` aplica/revierte dejando el dataset y la petición al día."""
    tenant = seed()

    with CaptureQueriesContext(connections["owner"]) as owner_queries:
        apply_req = requests.enqueue_apply(
            tenant.id,
            pack="toy",
            action="anular_pueblo",
            target="Villanueva",
            fecha=date(2027, 1, 10),
            reason="Fiesta local",
            special_id="dueno-anular_pueblo-villanueva-20270110",
            dataset="horarios",
            path="especiales/dueno-anular_pueblo-villanueva-20270110.yaml",
            content="resto: sin_servicio\n",
        )
    assert len(owner_queries) == 0
    assert apply_req.status == OwnerChangeRequest.Status.PENDING

    # El trabajo en Procrastinate lleva únicamente request_id (sin motivo ni contenido).
    with connections["owner"].cursor() as cursor:
        cursor.execute(
            "SELECT task_name, queue_name, args, lock FROM procrastinate_jobs WHERE task_name = %s",
            [PROCESS_OWNER_CHANGE],
        )
        rows = cursor.fetchall()
    assert len(rows) == 1
    task_name, queue_name, args, lock = rows[0]
    assert task_name == PROCESS_OWNER_CHANGE
    assert queue_name == OWNER_CHANGES
    parsed_args = json.loads(args) if isinstance(args, str) else args
    assert parsed_args == {"request_id": str(apply_req.id)}
    assert lock == f"ownerchange:{tenant.id}"

    run_owner_worker(concurrency=1)

    apply_req.refresh_from_db(using="owner")
    assert apply_req.status == OwnerChangeRequest.Status.DONE
    assert apply_req.processed_at is not None
    assert apply_req.error == ""
    assert apply_req.bounded_change_id is not None

    version = latest(tenant)
    assert version.version == 2
    assert version.files == {
        "base.yaml": "linea: 1\n",
        "especiales/dueno-anular_pueblo-villanueva-20270110.yaml": "resto: sin_servicio\n",
    }

    # Revertir: de nuevo, encolar no abre la conexión `"owner"`.
    with CaptureQueriesContext(connections["owner"]) as owner_queries_revert:
        revert_req = requests.enqueue_revert(tenant.id, apply_req.bounded_change_id)
    assert len(owner_queries_revert) == 0
    assert revert_req.status == OwnerChangeRequest.Status.PENDING

    run_owner_worker(concurrency=1)

    revert_req.refresh_from_db(using="owner")
    assert revert_req.status == OwnerChangeRequest.Status.DONE
    assert revert_req.processed_at is not None

    change = OwnerBoundedChange.objects.using("owner").get(pk=apply_req.bounded_change_id)
    assert change.reverted_at is not None
    version_after = latest(tenant)
    assert version_after.version == 3
    assert version_after.files == {"base.yaml": "linea: 1\n"}


def test_worker_owner_non_privileged_modules_never_import_actions_or_store() -> None:
    """C-05: `owner/requests.py`, `owner/dialog.py`, `owner/inbox.py` y `owner/menu.py`
    nunca importan `autobot.owner.actions` ni `autobot.tenancy.store`."""
    forbidden = ("autobot.owner.actions", "autobot.tenancy.store")
    for filename in ("requests.py", "dialog.py", "inbox.py", "menu.py"):
        tree = ast.parse((OWNER_SRC / filename).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                names = [module, *(f"{module}.{alias.name}" for alias in node.names)]
            else:
                continue
            for name in names:
                assert not any(name == bad or name.startswith(f"{bad}.") for bad in forbidden), (
                    f"{filename} importa {name}"
                )


def test_worker_owner_serializes_concurrent_requests_for_same_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-11: dos `OwnerChangeRequest` del mismo negocio pendientes a la vez, procesadas
    con `concurrency=4`, nunca corren en paralelo y el dataset final refleja las dos."""
    tenant = seed()

    req1 = requests.enqueue_apply(
        tenant.id,
        pack="toy",
        action="anular_pueblo",
        target="Villanueva",
        fecha=date(2027, 1, 10),
        reason="Fiesta 1",
        special_id="dueno-anular_pueblo-villanueva-20270110",
        dataset="horarios",
        path="especiales/dueno-anular_pueblo-villanueva-20270110.yaml",
        content="resto: sin_servicio\n",
    )
    req2 = requests.enqueue_apply(
        tenant.id,
        pack="toy",
        action="anular_pueblo",
        target="Alameda",
        fecha=date(2027, 1, 11),
        reason="Fiesta 2",
        special_id="dueno-anular_pueblo-alameda-20270111",
        dataset="horarios",
        path="especiales/dueno-anular_pueblo-alameda-20270111.yaml",
        content="resto: sin_servicio\n",
    )

    real_apply = actions.apply
    active = 0
    max_active = 0
    guard = threading.Lock()

    def instrumented_apply(*args: Any, **kwargs: Any) -> OwnerBoundedChange:
        nonlocal active, max_active
        with guard:
            active += 1
            max_active = max(max_active, active)
        # Pausa breve para que, si no existiera el candado, el segundo hilo entrase a la vez.
        time.sleep(0.15)
        try:
            return real_apply(*args, **kwargs)
        finally:
            with guard:
                active -= 1

    monkeypatch.setattr(actions, "apply", instrumented_apply)

    run_owner_worker(concurrency=4)

    assert max_active == 1
    req1.refresh_from_db(using="owner")
    req2.refresh_from_db(using="owner")
    assert req1.status == OwnerChangeRequest.Status.DONE
    assert req2.status == OwnerChangeRequest.Status.DONE

    version = latest(tenant)
    assert version.version == 3
    assert version.files == {
        "base.yaml": "linea: 1\n",
        "especiales/dueno-anular_pueblo-villanueva-20270110.yaml": "resto: sin_servicio\n",
        "especiales/dueno-anular_pueblo-alameda-20270111.yaml": "resto: sin_servicio\n",
    }


def test_worker_owner_reprocessing_done_request_is_idempotent() -> None:
    """Reprocesar una petición ya `done` (p. ej. tras un rescate) no hace nada."""
    tenant = seed()
    req = requests.enqueue_apply(
        tenant.id,
        pack="toy",
        action="anular_pueblo",
        target="Villanueva",
        fecha=date(2027, 1, 10),
        reason="Fiesta local",
        special_id="dueno-anular_pueblo-villanueva-20270110",
        dataset="horarios",
        path="especiales/dueno-anular_pueblo-villanueva-20270110.yaml",
        content="resto: sin_servicio\n",
    )
    run_owner_worker(concurrency=1)
    assert latest(tenant).version == 2

    worker.process_request(req.id)
    assert latest(tenant).version == 2
    assert OwnerBoundedChange.objects.using("owner").filter(tenant=tenant).count() == 1


def test_worker_owner_rejects_cross_tenant_revert() -> None:
    """Ni `enqueue_revert` ni `worker.process_request` permiten revertir un cambio de otro
    negocio (aislamiento entre tenants sin RLS)."""
    doc_a = tg_tenant("tga")
    doc_b = tg_tenant("tgb")
    seed_db(
        doc_a,
        doc_b,
        datasets={
            "tga": {"horarios": {"base.yaml": "linea: 1\n"}},
            "tgb": {"horarios": {"base.yaml": "linea: 1\n"}},
        },
    )
    tenant_a = Tenant.objects.using("owner").get(slug="tga")
    tenant_b = Tenant.objects.using("owner").get(slug="tgb")
    change_b = actions.apply(
        tenant_b,
        pack="toy",
        action="anular_pueblo",
        target="Villanueva",
        fecha=date(2027, 1, 10),
        reason="Fiesta B",
        special_id="dueno-anular_pueblo-villanueva-20270110",
        dataset="horarios",
        path="especiales/dueno-anular_pueblo-villanueva-20270110.yaml",
        content="resto: sin_servicio\n",
    )

    with pytest.raises(ValueError, match="no existe o no pertenece"):
        requests.enqueue_revert(tenant_a.id, change_b.pk)

    # Defensa en profundidad: aunque una fila maliciosa llegase a la tabla, worker-owner
    # la rechaza y nunca toca el dataset de tenant_b.
    bad_req = OwnerChangeRequest.objects.using("owner").create(
        tenant=tenant_a,
        kind=OwnerChangeRequest.Kind.REVERT,
        bounded_change=change_b,
    )
    with pytest.raises(ValueError, match="no pertenece al negocio"):
        worker.process_request(bad_req.id)

    bad_req.refresh_from_db(using="owner")
    assert bad_req.status == OwnerChangeRequest.Status.FAILED
    assert bad_req.processed_at is not None
    change_b.refresh_from_db(using="owner")
    assert change_b.reverted_at is None
    assert latest(tenant_b).version == 2


def test_worker_owner_marks_non_retryable_error_as_failed_and_retries_transient(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un error definitivo (`StoreError`) marca `failed` y no se reintenta; un error
    transitorio (`OperationalError`) deja la petición `pending` para reintento."""
    tenant = seed()

    req_fail = requests.enqueue_apply(
        tenant.id,
        pack="toy",
        action="anular_pueblo",
        target="Villanueva",
        fecha=date(2027, 1, 10),
        reason="Motivo",
        special_id="dueno-anular_pueblo-villanueva-20270110",
        dataset="horarios",
        path="especiales/dueno-anular_pueblo-villanueva-20270110.yaml",
        content="resto: sin_servicio\n",
    )

    def fail_store(*args: Any, **kwargs: Any) -> OwnerBoundedChange:
        raise StoreError("validation", "dataset inválido")

    monkeypatch.setattr(actions, "apply", fail_store)
    with pytest.raises(StoreError, match="dataset inválido"):
        worker.process_request(req_fail.id)

    req_fail.refresh_from_db(using="owner")
    assert req_fail.status == OwnerChangeRequest.Status.FAILED
    assert "dataset inválido" in req_fail.error
    assert req_fail.processed_at is not None

    req_retry = OwnerChangeRequest.objects.using("default").create(
        tenant=tenant,
        kind=OwnerChangeRequest.Kind.APPLY,
        pack="toy",
        action="anular_pueblo",
        target="Alameda",
        date=date(2027, 1, 12),
        reason="Motivo",
        special_id="dueno-anular_pueblo-alameda-20270112",
        dataset="horarios",
        path="especiales/dueno-anular_pueblo-alameda-20270112.yaml",
        content="resto: sin_servicio\n",
    )

    def fail_db(*args: Any, **kwargs: Any) -> OwnerBoundedChange:
        raise OperationalError("connection lost")

    monkeypatch.setattr(actions, "apply", fail_db)
    with pytest.raises(OperationalError, match="connection lost"):
        worker.process_request(req_retry.id)

    req_retry.refresh_from_db(using="owner")
    assert req_retry.status == OwnerChangeRequest.Status.PENDING
    assert req_retry.processed_at is None


def test_worker_owner_validacion_definitiva_marca_failed_y_envia_aviso_al_fallar() -> None:
    """AC-07: reproducido con el dataset demo real de `bus` (Posadas y Córdoba comparten
    las mismas líneas). La segunda anulación de pueblo para el mismo día choca con la
    primera en `tenancy.store.validate` (`StoreError`, no retryable): la petición queda
    `failed` y se encola un aviso al dueño que no expone el mensaje interno."""
    tenant = seed_bus()
    fecha = date(2027, 4, 7)

    write_posadas = _anular_pueblo_write("posadas", fecha, "Feria 1")
    req_posadas = requests.enqueue_apply(
        tenant.id,
        pack="bus",
        action=bus_owner_actions.ANULAR_ID,
        target="posadas",
        fecha=fecha,
        reason="Feria 1",
        special_id=Path(write_posadas.path).stem,
        dataset=write_posadas.dataset,
        path=write_posadas.path,
        content=write_posadas.content,
    )
    run_owner_worker()
    req_posadas.refresh_from_db(using="owner")
    assert req_posadas.status == OwnerChangeRequest.Status.DONE

    write_cordoba = _anular_pueblo_write("cordoba", fecha, "Feria 2")
    req_cordoba = requests.enqueue_apply(
        tenant.id,
        pack="bus",
        action=bus_owner_actions.ANULAR_ID,
        target="cordoba",
        fecha=fecha,
        reason="Feria 2",
        special_id=Path(write_cordoba.path).stem,
        dataset=write_cordoba.dataset,
        path=write_cordoba.path,
        content=write_cordoba.content,
    )
    run_owner_worker()

    req_cordoba.refresh_from_db(using="owner")
    assert req_cordoba.status == OwnerChangeRequest.Status.FAILED
    assert req_cordoba.processed_at is not None
    assert req_cordoba.error == "La configuración no es válida"

    notif = Notification.objects.using("owner").get(tenant_id=tenant.id)
    assert notif.kind == notifications.OWNER_CHANGE_FAILED_KIND
    assert notif.idem_key == f"owner_change_failed:{req_cordoba.id}"
    assert req_cordoba.error not in notif.text


def test_worker_owner_marca_failed_y_avisa_cuando_los_reintentos_agotados(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-08: un error `RETRYABLE` deja la petición `pending` mientras quedan reintentos,
    pero en el último intento (`last_attempt`, como decide `runtime/jobs.py` a partir de
    `OWNER_CHANGE_RETRY`) también la marca `failed` y avisa al dueño: nunca `pending` para
    siempre."""
    tenant = seed()
    req = requests.enqueue_apply(
        tenant.id,
        pack="toy",
        action="anular_pueblo",
        target="Villanueva",
        fecha=date(2027, 1, 10),
        reason="Motivo",
        special_id="dueno-anular_pueblo-villanueva-20270110",
        dataset="horarios",
        path="especiales/dueno-anular_pueblo-villanueva-20270110.yaml",
        content="resto: sin_servicio\n",
    )

    def fail_db(*args: Any, **kwargs: Any) -> OwnerBoundedChange:
        raise OperationalError("connection lost")

    monkeypatch.setattr(actions, "apply", fail_db)

    with pytest.raises(OperationalError, match="connection lost"):
        worker.process_request(req.id, last_attempt=False)
    req.refresh_from_db(using="owner")
    assert req.status == OwnerChangeRequest.Status.PENDING
    assert Notification.objects.using("owner").filter(tenant_id=tenant.id).count() == 0

    with pytest.raises(OperationalError, match="connection lost"):
        worker.process_request(req.id, last_attempt=True)

    req.refresh_from_db(using="owner")
    assert req.status == OwnerChangeRequest.Status.FAILED
    assert req.processed_at is not None

    notif = Notification.objects.using("owner").get(tenant_id=tenant.id)
    assert notif.kind == notifications.OWNER_CHANGE_FAILED_KIND
    assert notif.idem_key == f"owner_change_failed:{req.id}"


# Un especial válido, para que solo el recálculo (y no la validación del dataset) lo frene.
_FORGED_ESPECIAL = (
    "nombre: Manipulado\nfechas:\n- 03/05/2027\nresto: habitual\nlineas: {}\nhorario_normal: true\n"
)


def _forged_apply(tenant: Tenant, *, pack: str, action: str, fecha: date) -> OwnerChangeRequest:
    """Una fila como la que podría insertar `fp_app` sin pasar por el diálogo: la acción y
    la fecha son legítimas o no según el caso, lo que dice escribir nunca lo es."""
    return requests.enqueue_apply(
        tenant.id,
        pack=pack,
        action=action,
        target="",
        fecha=fecha,
        reason="",
        special_id="otro-especial",
        dataset="timetable",
        path="especiales/otro-especial.yaml",
        content=_FORGED_ESPECIAL,
    )


def test_worker_owner_recalcula_desde_catalogo_e_ignora_lo_que_dice_la_fila() -> None:
    """AC-09: el dataset, la ruta, el contenido y el `special_id` salen de la acción del
    catálogo real de `bus`, no de la fila."""
    tenant = seed_bus("bustgac09")
    antes = latest(tenant, "timetable").files
    req = _forged_apply(
        tenant, pack="bus", action=bus_owner_actions.HORARIO_NORMAL_ID, fecha=date(2027, 5, 1)
    )

    run_owner_worker()

    req.refresh_from_db(using="owner")
    assert req.status == OwnerChangeRequest.Status.DONE
    path = "especiales/dueno-horario-normal-20270501.yaml"
    despues = latest(tenant, "timetable").files
    assert set(despues) - set(antes) == {path}
    assert "horario_normal: true" in despues[path]
    assert all("Manipulado" not in texto for texto in despues.values())
    assert req.bounded_change_id is not None
    change = OwnerBoundedChange.objects.using("owner").get(pk=req.bounded_change_id)
    assert (change.dataset, change.path) == ("timetable", path)
    assert change.special_id == "dueno-horario-normal-20270501"


@pytest.mark.parametrize(
    ("pack", "action"),
    [("bus", "accion-que-ya-no-existe"), ("toy", "anular_pueblo")],
    ids=["accion-fuera-del-catalogo", "pack-de-otro-negocio"],
)
def test_worker_owner_recalcula_desde_catalogo_y_falla_si_no_esta(pack: str, action: str) -> None:
    """AC-09: si el pack o la acción no están en el catálogo del negocio, no se escribe nada,
    la petición queda `failed` y el dueño recibe el aviso."""
    tenant = seed_bus("bustgac09b")
    version = latest(tenant, "timetable").version
    req = _forged_apply(tenant, pack=pack, action=action, fecha=date(2027, 5, 1))

    run_owner_worker()

    req.refresh_from_db(using="owner")
    assert req.status == OwnerChangeRequest.Status.FAILED
    assert latest(tenant, "timetable").version == version
    assert not OwnerBoundedChange.objects.using("owner").filter(tenant=tenant).exists()
    notif = Notification.objects.using("owner").get(tenant_id=tenant.id)
    assert notif.kind == notifications.OWNER_CHANGE_FAILED_KIND
