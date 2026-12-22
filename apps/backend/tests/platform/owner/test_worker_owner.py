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
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from django.db import OperationalError, connections
from django.test.utils import CaptureQueriesContext
from procrastinate.contrib.django.django_connector import DjangoConnector

from autobot.owner import actions, requests, worker
from autobot.runtime.jobs import OWNER_CHANGES, PROCESS_OWNER_CHANGE, app
from autobot.runtime.models import OwnerChangeRequest
from autobot.tenancy.models import OwnerBoundedChange, Tenant, TenantDatasetVersion
from autobot.tenancy.store import StoreError
from packs.registry import PACKS as REGISTERED
from tests.helpers.integration import tg_tenant
from tests.platform.tenancy.helpers import PACKS, seed_db

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]

OWNER_SRC = Path(__file__).resolve().parents[3] / "src" / "autobot" / "owner"


@pytest.fixture(autouse=True)
def packs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("packs.registry.PACKS", PACKS | REGISTERED)


def seed(slug: str = "tg") -> Tenant:
    doc = tg_tenant(slug)
    seed_db(doc, datasets={slug: {"horarios": {"base.yaml": "linea: 1\n"}}})
    return Tenant.objects.using("owner").get(slug=slug)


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
