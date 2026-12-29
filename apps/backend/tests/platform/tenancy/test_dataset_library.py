"""The dataset library (ADR-013): versioned, tenant-independent datasets, copied
(never referenced) into a tenant's own `TenantDatasetVersion`."""

import threading
from datetime import UTC, date, datetime
from typing import Any

import pytest
import yaml
from django.db import connections

from autobot.owner import actions
from autobot.panel.services.tenants import tenant_dataset_status
from autobot.tenancy import dataset_library, store
from autobot.tenancy.models import OwnerBoundedChange, Tenant, TenantDatasetVersion
from autobot.tenancy.registry import get_registry, source_from_dir
from autobot.tenancy.store import datasets as store_datasets
from packs.registry import PACKS as REGISTERED
from tests.helpers.integration import tg_tenant
from tests.platform.tenancy.helpers import PACKS

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner"])

# `posadas-cordoba` sirve el pueblo `posadas` del dataset demo real
# (`packs/bus/template/datasets/timetable`); `10/01/2027` cae dentro de la
# vigencia de su calendario (01/01/2026 - 31/08/2027).
UNA_FECHA = date(2027, 1, 10)


def especial_anular_posadas(nombre: str) -> str:
    return yaml.safe_dump(
        {
            "nombre": nombre,
            "fechas": [UNA_FECHA.strftime("%d/%m/%Y")],
            "resto": "habitual",
            "lineas": {"posadas-cordoba": "sin_servicio"},
        },
        allow_unicode=True,
        sort_keys=False,
    )


TOWNS = ["Posadas", "Córdoba"]


@pytest.fixture(autouse=True)
def packs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("packs.registry.PACKS", PACKS | REGISTERED)


def bus_template() -> Any:
    template = REGISTERED["bus"].template
    assert template is not None
    return source_from_dir(template)


def bus_files(town_count: int = 2) -> dict[str, str]:
    return dict(bus_template().datasets["timetable"])


def latest_version(pack: str, dataset: str, name: str) -> int:
    entry = dataset_library.latest(pack, dataset, name)
    assert entry is not None
    return entry.version


def test_push_creates_a_version_and_a_summary() -> None:
    entry = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="prueba",
        files=bus_files(),
        author="operator",
        comment="Primera subida",
        base_sha=None,
    )
    assert entry is not None
    assert entry.version == 1
    assert entry.summary["pueblos"]
    assert latest_version("bus", "timetable", "prueba") == 1


def test_push_is_a_noop_when_content_is_identical() -> None:
    files = bus_files()
    first = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="x",
        files=files,
        author="a",
        comment="1",
        base_sha=None,
    )
    assert first is not None
    again = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="x",
        files=files,
        author="a",
        comment="2",
        base_sha=first.sha256,
    )
    assert again is None
    assert latest_version("bus", "timetable", "x") == 1


def test_push_rejects_a_stale_base_sha() -> None:
    files = bus_files()
    first = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="y",
        files=files,
        author="a",
        comment="1",
        base_sha=None,
    )
    assert first is not None
    changed = {**files, "note.txt": "extra"}
    with pytest.raises(dataset_library.LibraryError):
        dataset_library.push(
            pack="bus",
            dataset="timetable",
            name="y",
            files=changed,
            author="a",
            comment="2",
            base_sha="not-the-real-sha",
        )
    assert latest_version("bus", "timetable", "y") == 1


def test_push_rejects_data_the_pack_cannot_validate() -> None:
    with pytest.raises(dataset_library.LibraryError):
        dataset_library.push(
            pack="bus",
            dataset="timetable",
            name="broken",
            files={"calendario.yaml": "{}"},
            author="a",
            comment="bad",
            base_sha=None,
        )
    assert dataset_library.latest("bus", "timetable", "broken") is None


def test_list_entries_reports_the_latest_version_of_each_name() -> None:
    files = bus_files()
    dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="a",
        files=files,
        author="x",
        comment="",
        base_sha=None,
    )
    v1 = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="b",
        files=files,
        author="x",
        comment="",
        base_sha=None,
    )
    assert v1 is not None
    changed = {**files, "note.txt": "x"}
    dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="b",
        files=changed,
        author="x",
        comment="v2",
        base_sha=v1.sha256,
    )
    entries = {e.name: e.version for e in dataset_library.list_entries("bus", "timetable")}
    assert entries == {"a": 1, "b": 2}


def test_create_tenant_requires_a_dataset_choice_for_bus() -> None:
    doc = tg_tenant("sindatos", pack="bus", config=REGISTERED["bus"].template)
    doc["config"] = {}
    # Build a minimal valid config via the template, the dataset choice is what's
    # actually under test here.
    template = bus_template()
    doc["config"] = template.document["config"]
    with pytest.raises(store.StoreError) as error:
        store.create_tenant(document=doc, actor="user", comment="x")
    assert error.value.code == "bad_request"


def test_create_tenant_with_a_library_choice_records_its_origin() -> None:
    from autobot.tenancy.models import TenantDatasetVersion

    files = bus_files()
    entry = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="origen",
        files=files,
        author="a",
        comment="",
        base_sha=None,
    )
    assert entry is not None
    template = bus_template()
    doc = tg_tenant("conorigen", pack="bus", config=template.document["config"])
    store.create_tenant(
        document=doc,
        datasets={"timetable": entry.files},
        dataset_origins={"timetable": dataset_library.origin(entry)},
        actor="user",
        comment="x",
    )
    row = TenantDatasetVersion.objects.using("owner").get(tenant__slug="conorigen")
    assert (row.source_name, row.source_version, row.source_sha) == (
        "origen",
        1,
        entry.sha256,
    )


def test_apply_to_tenant_copies_a_newer_version(settings: Any) -> None:
    from autobot.tenancy.models import TenantDatasetVersion

    files = bus_files()
    v1 = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="z",
        files=files,
        author="a",
        comment="",
        base_sha=None,
    )
    assert v1 is not None
    template = bus_template()
    doc = tg_tenant("clientez", pack="bus", config=template.document["config"])
    store.create_tenant(
        document=doc,
        datasets={"timetable": v1.files},
        dataset_origins={"timetable": dataset_library.origin(v1)},
        actor="user",
        comment="x",
    )
    changed = {**files, "note.txt": "cambio"}
    v2 = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="z",
        files=changed,
        author="a",
        comment="v2",
        base_sha=v1.sha256,
    )
    assert v2 is not None
    result = dataset_library.apply_to_tenant(
        "clientez", "timetable", pack="bus", name="z", version=None, actor="user", comment=""
    )
    assert result.version == 2
    row = TenantDatasetVersion.objects.using("owner").get(tenant__slug="clientez", version=2)
    assert (row.source_name, row.source_version) == ("z", 2)


def test_apply_to_tenant_reports_no_change_without_creating_a_version() -> None:

    files = bus_files()
    v1 = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="w",
        files=files,
        author="a",
        comment="",
        base_sha=None,
    )
    assert v1 is not None
    template = bus_template()
    doc = tg_tenant("clientew", pack="bus", config=template.document["config"])
    store.create_tenant(
        document=doc,
        datasets={"timetable": v1.files},
        dataset_origins={"timetable": dataset_library.origin(v1)},
        actor="user",
        comment="x",
    )
    result = dataset_library.apply_to_tenant(
        "clientew", "timetable", pack="bus", name="w", version=None, actor="user", comment=""
    )
    assert result.version is None


RUTA_DUENO = "especiales/dueno-anular-posadas-20270110.yaml"


def cliente_con_cambio_del_dueno(slug: str) -> tuple[Tenant, dict[str, str]]:
    """Un negocio con la v1 de la biblioteca y un cambio del dueño el `UNA_FECHA`; en la
    biblioteca ya hay una v2. Devuelve el negocio y los ficheros de la v2."""
    files = bus_files()
    v1 = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name=slug,
        files=files,
        author="a",
        comment="",
        base_sha=None,
    )
    assert v1 is not None
    doc = tg_tenant(slug, pack="bus", config=bus_template().document["config"])
    store.create_tenant(
        document=doc,
        datasets={"timetable": v1.files},
        dataset_origins={"timetable": dataset_library.origin(v1)},
        actor="user",
        comment="x",
    )
    tenant = Tenant.objects.using("owner").get(slug=slug)
    actions.apply(
        tenant,
        pack="bus",
        action="anular",
        target="posadas",
        fecha=UNA_FECHA,
        reason="Fiesta local",
        special_id="dueno-anular-posadas-20270110",
        dataset="timetable",
        path=RUTA_DUENO,
        content=especial_anular_posadas("Fiesta local"),
    )
    changed = {**files, "note.txt": "cambio"}
    v2 = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name=slug,
        files=changed,
        author="a",
        comment="v2",
        base_sha=v1.sha256,
    )
    assert v2 is not None
    return tenant, changed


def aplicar(slug: str, now: datetime) -> dataset_library.ApplyResult:
    return dataset_library.apply_to_tenant(
        slug,
        "timetable",
        pack="bus",
        name=slug,
        version=None,
        actor="user",
        comment="",
        now=now,
    )


def vigente(tenant: Tenant) -> TenantDatasetVersion:
    version = store_datasets.latest_version(tenant.id, "timetable")
    assert version is not None
    return version


def test_aplicar_conserva_los_cambios_del_dueno_de_hoy_en_adelante() -> None:
    tenant, v2 = cliente_con_cambio_del_dueno("conserva")
    # El mismo día en Madrid, aunque en UTC todavía sea el anterior al siguiente.
    result = aplicar("conserva", datetime(2027, 1, 10, 22, 30, tzinfo=UTC))
    assert result.version == 3
    assert result.owner_dates_kept == (UNA_FECHA,)
    assert vigente(tenant).files == {**v2, RUTA_DUENO: especial_anular_posadas("Fiesta local")}


def test_aplicar_descarta_los_cambios_del_dueno_ya_pasados() -> None:
    tenant, v2 = cliente_con_cambio_del_dueno("pasado")
    # 23:30 UTC del día 10 ya es día 11 en Madrid.
    result = aplicar("pasado", datetime(2027, 1, 10, 23, 30, tzinfo=UTC))
    assert result.version == 3
    assert result.owner_dates_kept == ()
    assert vigente(tenant).files == v2


def test_revertir_despues_de_aplicar_deja_los_horarios_nuevos() -> None:
    tenant, v2 = cliente_con_cambio_del_dueno("revierte")
    aplicar("revierte", datetime(2027, 1, 2, tzinfo=UTC))
    change = OwnerBoundedChange.objects.using("owner").get(tenant=tenant)
    actions.revert(change)
    assert vigente(tenant).files == v2
    assert vigente(tenant).source_version == 2


def test_aplicar_no_pierde_en_silencio_un_cambio_sin_fichero() -> None:
    tenant, _v2 = cliente_con_cambio_del_dueno("sinfichero")
    OwnerBoundedChange.objects.using("owner").filter(tenant=tenant).update(path="especiales/x.yaml")
    with pytest.raises(dataset_library.LibraryError, match="10/01/2027"):
        aplicar("sinfichero", datetime(2027, 1, 2, tzinfo=UTC))
    assert vigente(tenant).version == 2


def test_un_cambio_del_dueno_no_quita_el_boton_aplicar() -> None:
    """La copia sigue sabiendo de qué entrada viene, y solo hay versión más nueva si la hay
    en la biblioteca, no porque el fichero del dueño cambie el contenido."""
    tenant, _v2 = cliente_con_cambio_del_dueno("boton")
    get_registry(force=True)  # como PanelFreshConfigMiddleware antes de cada petición
    status = tenant_dataset_status("boton", "timetable")
    assert (status.source_name, status.source_version) == ("boton", 1)
    assert status.newer_version_available == 2
    aplicar("boton", datetime(2027, 1, 2, tzinfo=UTC))
    status = tenant_dataset_status("boton", "timetable")
    assert (status.source_version, status.newer_version_available) == (2, None)
    assert RUTA_DUENO in vigente(tenant).files


def test_apply_to_tenant_carrera_con_cambio_acotado(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-05: un `actions.apply` que ya tiene el lock de `validate.lock()` gana la
    carrera; `apply_to_tenant`, que espera ese mismo lock, ve el `OwnerBoundedChange`
    ya activo cuando por fin lo adquiere y conserva su fichero."""
    files = bus_files()
    v1 = dataset_library.push(
        pack="bus",
        dataset="timetable",
        name="carrera-lib",
        files=files,
        author="a",
        comment="",
        base_sha=None,
    )
    assert v1 is not None
    template = bus_template()
    doc = tg_tenant("clientecarrera", pack="bus", config=template.document["config"])
    store.create_tenant(
        document=doc,
        datasets={"timetable": v1.files},
        dataset_origins={"timetable": dataset_library.origin(v1)},
        actor="user",
        comment="x",
    )
    tenant = Tenant.objects.using("owner").get(slug="clientecarrera")

    holder_ready, release = threading.Event(), threading.Event()
    original_latest_version = store_datasets.latest_version

    def paused_latest_version(tenant_id: Any, name: str) -> Any:
        result = original_latest_version(tenant_id, name)
        holder_ready.set()
        release.wait(5)
        return result

    monkeypatch.setattr(actions, "latest_version", paused_latest_version)

    contenido = especial_anular_posadas("Fiesta local")

    def apply_change() -> None:
        actions.apply(
            tenant,
            pack="bus",
            action="anular",
            target="posadas",
            fecha=UNA_FECHA,
            reason="Fiesta local",
            special_id="dueno-anular-posadas-20270110",
            dataset="timetable",
            path="especiales/dueno-anular-posadas-20270110.yaml",
            content=contenido,
        )
        connections.close_all()

    thread = threading.Thread(target=apply_change)
    thread.start()
    holder_ready.wait(5)
    threading.Timer(0.3, release.set).start()
    result = dataset_library.apply_to_tenant(
        "clientecarrera",
        "timetable",
        pack="bus",
        name="carrera-lib",
        version=None,
        actor="user",
        comment="",
        now=datetime(2027, 1, 2, tzinfo=UTC),
    )
    thread.join()
    assert result.owner_dates_kept == (UNA_FECHA,)

    change = OwnerBoundedChange.objects.using("owner").get(tenant=tenant, reverted_at__isnull=True)
    version = (
        TenantDatasetVersion.objects.using("owner")
        .filter(tenant=tenant, name="timetable")
        .order_by("-version")
        .first()
    )
    assert version is not None
    assert version.files.get(change.path) == contenido


def test_push_race_on_the_unique_version_becomes_a_clean_library_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two uploads that both read the same `prior` must not surface a raw
    IntegrityError: the loser gets the same "bájala primero" error."""
    kwargs: dict[str, Any] = {
        "pack": "bus",
        "dataset": "timetable",
        "name": "carrera",
        "author": "operator",
        "comment": "x",
        "base_sha": None,
    }
    assert dataset_library.push(files=bus_files(), **kwargs) is not None
    monkeypatch.setattr(dataset_library, "latest", lambda *a, **k: None)  # a stale read
    changed = {**bus_files(), "note.txt": "other"}
    with pytest.raises(dataset_library.LibraryError, match="más reciente"):
        dataset_library.push(files=changed, **kwargs)
