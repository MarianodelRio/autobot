"""El servicio de escritura acotada del dueño: aplica un fichero ya construido sobre el
dataset vigente, lo registra (`OwnerBoundedChange`) y puede revertirlo. No conoce qué
representa el fichero ni qué pack lo ha generado (eso es de `core/pack.py`/`packs/*`,
CHG-7.1/7.2): aquí se prueba con el pack `toy` y un dataset cualquiera."""

from datetime import date
from typing import Any

import pytest

from autobot.ops.models import AuditEvent
from autobot.owner import actions
from autobot.tenancy.models import OwnerBoundedChange, Tenant, TenantDatasetVersion
from packs.registry import PACKS as REGISTERED
from tests.helpers.integration import tg_tenant
from tests.platform.tenancy.helpers import PACKS, seed_db

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner"])


@pytest.fixture(autouse=True)
def packs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("packs.registry.PACKS", PACKS | REGISTERED)


def seed() -> Tenant:
    doc = tg_tenant("tg")
    seed_db(doc, datasets={"tg": {"horarios": {"base.yaml": "linea: 1\n"}}})
    return Tenant.objects.using("owner").get(slug="tg")


def latest(tenant: Tenant, name: str = "horarios") -> TenantDatasetVersion:
    version = (
        TenantDatasetVersion.objects.using("owner")
        .filter(tenant=tenant, name=name)
        .order_by("-version")
        .first()
    )
    assert version is not None
    return version


def test_apply_writes_file_over_the_current_dataset_and_registers_the_change() -> None:
    tenant = seed()
    change = actions.apply(
        tenant,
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
    version = latest(tenant)
    assert version.version == 2
    assert version.files == {
        "base.yaml": "linea: 1\n",
        "especiales/dueno-anular_pueblo-villanueva-20270110.yaml": "resto: sin_servicio\n",
    }
    assert version.author == actions.ACTOR
    assert change.dataset_version == 2
    assert change.reverted_at is None
    assert change.target == "Villanueva" and change.reason == "Fiesta local"

    events = list(AuditEvent.objects.using("owner").filter(action="dataset.import"))
    assert len(events) == 1
    assert events[0].actor == actions.ACTOR
    # El actor nunca lleva el teléfono ni el nombre del dueño (AC-07).
    assert "100000001" not in events[0].actor


def test_apply_retried_with_the_same_special_id_does_not_duplicate_anything() -> None:
    tenant = seed()
    kwargs: dict[str, Any] = dict(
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
    first = actions.apply(tenant, **kwargs)
    second = actions.apply(tenant, **kwargs)

    assert first.pk == second.pk
    assert latest(tenant).version == 2
    assert OwnerBoundedChange.objects.using("owner").filter(tenant=tenant).count() == 1


def test_revert_removes_the_file_marks_reverted_at_and_is_idempotent() -> None:
    tenant = seed()
    change = actions.apply(
        tenant,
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

    reverted = actions.revert(change)
    version = latest(tenant)
    assert version.version == 3
    assert version.files == {"base.yaml": "linea: 1\n"}
    assert reverted.reverted_at is not None

    # Revertir otra vez no crea una versión nueva ni cambia nada más.
    actions.revert(reverted)
    assert latest(tenant).version == 3


def test_apply_retried_with_the_same_special_id_but_motivo_distinto_rewrites_the_change() -> None:
    tenant = seed()
    kwargs: dict[str, Any] = dict(
        pack="toy",
        action="anular_pueblo",
        target="Villanueva",
        fecha=date(2027, 1, 10),
        special_id="dueno-anular_pueblo-villanueva-20270110",
        dataset="horarios",
        path="especiales/dueno-anular_pueblo-villanueva-20270110.yaml",
    )
    first = actions.apply(tenant, reason="Fiesta local", content="resto: sin_servicio\n", **kwargs)
    second = actions.apply(tenant, reason="Avería del autobús", content="resto: avisar\n", **kwargs)

    assert first.pk == second.pk
    assert OwnerBoundedChange.objects.using("owner").filter(tenant=tenant).count() == 1
    assert second.reason == "Avería del autobús"
    version = latest(tenant)
    assert version.version == 3
    assert version.files["especiales/dueno-anular_pueblo-villanueva-20270110.yaml"] == (
        "resto: avisar\n"
    )
    assert second.dataset_version == version.version


def test_a_reverted_change_can_be_applied_again_as_a_new_change() -> None:
    tenant = seed()
    kwargs: dict[str, Any] = dict(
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
    first = actions.apply(tenant, **kwargs)
    actions.revert(first)
    second = actions.apply(tenant, **kwargs)

    assert second.pk != first.pk
    assert second.reverted_at is None
    assert OwnerBoundedChange.objects.using("owner").filter(tenant=tenant).count() == 2
