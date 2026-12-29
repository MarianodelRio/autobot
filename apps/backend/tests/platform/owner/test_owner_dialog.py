"""Tests del motor de diálogo guiado del bot de dueños (CHG-7.4, AC-05, AC-09,
C-01..C-05).

Usa el mismo arnés de webhook real y base de datos real que `test_owner_bot.py`, con
negocios reales del pack `bus` (plantilla `packs/bus/template/`) y packs sintéticos
para probar paginación, errores de `apply`, multi-tenant, cancelación, expiración y
reintentos de Telegram."""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from django.db import connections
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pydantic import BaseModel
from pytest_django import Settings

from autobot.channels.base import RetryLater
from autobot.owner import inbox, menu
from autobot.runtime.jobs import OWNER_CHANGES, PROCESS_OWNER_CHANGE
from autobot.runtime.models import OwnerChangeRequest, OwnerDialogState, OwnerEvent
from autobot.tenancy.models import TenantDatasetVersion
from autobot.tenancy.registry import get_registry, reset_registry
from core.errors import TransientError
from core.limits import MAX_LIST_ROWS, plan_sends
from core.pack import (
    OwnerAction,
    OwnerActionAnswers,
    OwnerActionConfirmStep,
    OwnerActionDateStep,
    OwnerActionError,
    OwnerActionOption,
    OwnerActionTargetStep,
    OwnerActionTextStep,
    OwnerActionWrite,
    Pack,
    PackContext,
    PackResult,
)
from packs.bus.owner_actions import ANULAR_POR_PUEBLO
from packs.bus.pack import pack as bus_pack
from packs.registry import PACKS as REGISTERED_PACKS
from tests.helpers.integration import Providers, demo_tenant, providers, wa_tenant
from tests.platform.owner.test_owner_bot import (
    OWNER_CHAT,
    SECRET,
    link,
    post,
    press,
    receive,
    say,
    texts,
)
from tests.platform.owner.test_worker_owner import run_owner_worker
from tests.platform.tenancy.helpers import PACKS as TOY_PACKS
from tests.platform.tenancy.helpers import TG_SECRETS, seed_db

__all__ = ["providers"]

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]

BUS_TEMPLATE = Path(__file__).resolve().parents[3] / "src" / "packs" / "bus" / "template"


@pytest.fixture(autouse=True)
def notify_bot(settings: Settings) -> Iterator[None]:
    settings.NOTIFY_BOT_TOKEN = "123:NOTIFY-TOKEN"
    settings.NOTIFY_BOT_WEBHOOK_SECRET = SECRET
    settings.OWNER_SUPPORT_EMAIL = "soporte@autobot.invalid"
    yield


def _bus_files() -> dict[str, str]:
    root = BUS_TEMPLATE / "datasets" / "timetable"
    return {
        str(p.relative_to(root).as_posix()): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _bus_doc(slug: str, name: str, *, demo: bool = True) -> dict[str, Any]:
    doc: dict[str, Any] = yaml.safe_load(
        (BUS_TEMPLATE / "document.yaml").read_text(encoding="utf-8")
    )
    doc["id"] = str(uuid.uuid7())
    doc["slug"] = slug
    doc["name"] = name
    doc["config"]["business_name"] = name
    if demo:
        doc["demo"] = {"description": f"Demo {name}"}
        doc.pop("channel", None)
    else:
        doc.pop("demo", None)
        clean = slug.replace("-", "")
        doc["channel"] = {
            "type": "telegram",
            "public_id": f"pub{clean}0000",
            "bot_username": f"{slug.replace('-', '_')}_bot",
        }
    return doc


def _seed_bus(
    monkeypatch: pytest.MonkeyPatch,
    *docs: dict[str, Any],
    extra_packs: dict[str, Pack] | None = None,
) -> None:
    # «Anular por pueblo» está fuera del catálogo de `bus`, pero es la acción que recorre
    # los cuatro tipos de paso del motor: aquí se ofrece junto a la del catálogo.
    bus = replace(bus_pack, owner_actions=(*bus_pack.owner_actions, ANULAR_POR_PUEBLO))
    all_packs = dict(TOY_PACKS) | dict(REGISTERED_PACKS) | {"bus": bus} | (extra_packs or {})
    monkeypatch.setattr("packs.registry.PACKS", all_packs)
    files = _bus_files()
    datasets = {d["slug"]: {"timetable": dict(files)} for d in docs if d["pack"] == "bus"}
    secrets = {d["slug"]: TG_SECRETS for d in docs if "channel" in d}
    seed_db(*docs, secrets=secrets, datasets=datasets)


def _last_buttons(providers: Providers) -> list[tuple[str, str]]:
    markup = providers.telegram[-1][1]["reply_markup"]["inline_keyboard"]
    return [(b["callback_data"], b["text"]) for row in markup for b in row]


# ── Menú dinámico (C-03, AC-06) ────────────────────────────────────────────


def test_dialog_menu_shows_bus_actions_and_respects_common_limits(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        assert post(say(OWNER_CHAT, "hola")) == 200
        buttons = _last_buttons(providers)
        payloads = [pid for pid, _ in buttons]
        assert "act:bus:bus-anular-pueblo" in payloads
        assert ("act:bus:bus-horario-normal", "Activar horario normal") in buttons
        assert "act:bus:bus-horario-normal" in payloads
        assert len(payloads) <= MAX_LIST_ROWS
        chat = menu.OwnerChat(chat_id=OWNER_CHAT, tenants=[get_registry().by_slug["bus-uno"]])
        plan_sends(menu.menu_replies(chat, "Hola"), strict=True)
    finally:
        reset_registry()


def test_dialog_menu_for_pack_without_actions_stays_unchanged(
    tenants: Any, providers: Providers
) -> None:
    tenants(wa_tenant())
    link("wa")
    assert post(say(OWNER_CHAT, "hola")) == 200
    payloads = [pid for pid, _ in _last_buttons(providers)]
    assert payloads == [o.id for o in menu.MENU]
    assert not any(pid.startswith("act:") for pid in payloads)


def test_dialog_menu_deduplicates_actions_across_two_bus_tenants(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    _seed_bus(
        monkeypatch,
        _bus_doc("demo-bus-a", "Bus Norte"),
        _bus_doc("demo-bus-b", "Bus Sur"),
    )
    link("demo-bus-a")
    link("demo-bus-b")
    try:
        assert post(say(OWNER_CHAT, "hola")) == 200
        payloads = [pid for pid, _ in _last_buttons(providers)]
        assert payloads.count("act:bus:bus-anular-pueblo") == 1
        assert payloads.count("act:bus:bus-horario-normal") == 1
    finally:
        reset_registry()


def test_dialog_menu_splits_when_options_exceed_max_list_rows(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    settings.OPS_TELEGRAM_CHAT_ID = str(OWNER_CHAT)
    extra_action = OwnerAction(
        id="bus-extra",
        title="Una acción muy larga 24",  # cabe en una fila, no en un botón
        steps=(OwnerActionConfirmStep(label="¿Confirmas?"),),
        apply=lambda ctx, ans: OwnerActionWrite("timetable", "especiales/x.yaml", "x: 1\n"),
    )
    bus_extended = copy.copy(bus_pack)
    object.__setattr__(
        bus_extended, "owner_actions", (*bus_pack.owner_actions, ANULAR_POR_PUEBLO, extra_action)
    )
    _seed_bus(
        monkeypatch,
        _bus_doc("bus-op", "Bus Operador", demo=False),
        extra_packs={"bus": bus_extended},
    )
    try:
        tenant = get_registry().by_slug["bus-op"]
        chat = menu.OwnerChat(chat_id=OWNER_CHAT, tenants=[tenant], operator=True)
        assert len(menu.options(chat)) == 12
        replies = menu.menu_replies(chat, "Menú completo")
        assert len(replies) == 2
        assert "Una acción muy larga 24" in str(replies[1])
        plan_sends(replies, strict=True)
    finally:
        reset_registry()


# ── Flujo completo de un negocio bus (C-03, C-04, C-05) ────────────────────


def test_dialog_bus_anular_pueblo_enqueues_request_without_owner_connection(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    tenant = get_registry().by_slug["bus-uno"]
    try:
        with CaptureQueriesContext(connections["owner"]) as owner_queries:
            # 1. Pulsar la acción en el menú → pide pueblo.
            assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200
            assert OwnerDialogState.objects.filter(chat_id=OWNER_CHAT, tenant_id=tenant.id).exists()
            assert any(pid == "dlg:o:posadas" for pid, _ in _last_buttons(providers))

            # 2. Elegir pueblo → pide fecha.
            assert post(press(OWNER_CHAT, "dlg:o:posadas")) == 200
            assert "DD/MM/AAAA" in texts(providers)[-1]

            # 3. Escribir fecha futura → pide motivo.
            assert post(say(OWNER_CHAT, "15/06/2027")) == 200
            assert "motivo" in texts(providers)[-1].lower()

            # 4. Escribir motivo → pide confirmación con resumen.
            assert post(say(OWNER_CHAT, "Feria local")) == 200
            summary = texts(providers)[-1]
            assert "Posadas" in summary and "15/06/2027" in summary and "Feria local" in summary
            assert [pid for pid, _ in _last_buttons(providers)] == ["dlg:ok", "dlg:cancel"]

            # 5. Confirmar → encola OwnerChangeRequest y cierra diálogo sin tocar `"owner"`.
            assert post(press(OWNER_CHAT, "dlg:ok")) == 200
            assert "registrado" in texts(providers)[-1].lower()

        assert len(owner_queries) == 0
        assert not OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()

        req = OwnerChangeRequest.objects.using("owner").get()
        assert req.tenant_id == tenant.id
        assert req.kind == OwnerChangeRequest.Kind.APPLY
        assert req.status == OwnerChangeRequest.Status.PENDING
        assert req.pack == "bus"
        assert req.action == "bus-anular-pueblo"
        assert req.target == "posadas"
        assert req.date == date(2027, 6, 15)
        assert req.reason == "Feria local"
        assert req.special_id == "dueno-anular-posadas-20270615"
        assert req.dataset == "timetable"
        assert req.path == "especiales/dueno-anular-posadas-20270615.yaml"
        assert "sin_servicio" in req.content

        # Cola `owner_changes` con solo `request_id` y candado por tenant.
        with connections["owner"].cursor() as cursor:
            cursor.execute(
                "SELECT task_name, queue_name, args, lock FROM procrastinate_jobs"
                " WHERE task_name = %s",
                [PROCESS_OWNER_CHANGE],
            )
            rows = cursor.fetchall()
        assert len(rows) == 1
        task_name, queue_name, args, lock = rows[0]
        parsed_args = json.loads(args) if isinstance(args, str) else args
        assert (task_name, queue_name, parsed_args, lock) == (
            PROCESS_OWNER_CHANGE,
            OWNER_CHANGES,
            {"request_id": str(req.id)},
            f"ownerchange:{tenant.id}",
        )

        # `worker-owner` procesa la cola y escribe una nueva versión válida del dataset.
        run_owner_worker(concurrency=1)
        req.refresh_from_db(using="owner")
        assert req.status == OwnerChangeRequest.Status.DONE
        version = (
            TenantDatasetVersion.objects.using("owner")
            .filter(tenant_id=tenant.id, name="timetable")
            .order_by("-version")
            .first()
        )
        assert version is not None and version.version == 2
        assert req.path in version.files
    finally:
        reset_registry()


def test_dialog_bus_horario_normal_flow(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        assert post(press(OWNER_CHAT, "act:bus:bus-horario-normal")) == 200
        # Un día ya normal se explica y vuelve a pedir la fecha.
        assert post(say(OWNER_CHAT, "15/06/2027")) == 200
        assert "ya tiene horario normal" in texts(providers)[-1]
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 0

        assert post(say(OWNER_CHAT, "01/05/2027")) == 200
        assert "Festivo: Fiesta del Trabajo" in texts(providers)[-1]
        assert [pid for pid, _ in _last_buttons(providers)] == ["dlg:ok", "dlg:cancel"]
        assert post(press(OWNER_CHAT, "dlg:ok")) == 200

        req = OwnerChangeRequest.objects.using("owner").get()
        assert req.action == "bus-horario-normal"
        assert req.reason == ""
        assert req.date == date(2027, 5, 1)
        assert req.special_id == "dueno-horario-normal-20270501"
        assert "horario_normal: true" in req.content

        run_owner_worker(concurrency=1)
        req.refresh_from_db(using="owner")
        assert req.status == OwnerChangeRequest.Status.DONE

        # «Mis cambios» lo lista por su título, sin objetivo, y se puede deshacer.
        assert post(press(OWNER_CHAT, menu.CHANGES_PAYLOAD)) == 200
        listado = texts(providers)[-1]
        assert "01/05/2027 · Activar horario normal" in listado
        assert "()" not in listado
        ((payload, titulo),) = [b for b in _last_buttons(providers) if "owner:rev:" in b[0]]
        assert titulo == "↩️ 01/05/2027"
        assert post(press(OWNER_CHAT, payload)) == 200
        assert "Activar horario normal" in texts(providers)[-1]
        run_owner_worker(concurrency=1)
        version = TenantDatasetVersion.objects.using("owner").order_by("-version").first()
        assert version is not None
        assert "especiales/dueno-horario-normal-20270501.yaml" not in version.files
    finally:
        reset_registry()


# ── Validaciones de pasos (C-01, C-02, C-03) ───────────────────────────────


def test_dialog_rejects_invalid_inputs_at_every_step(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200

        # Paso objetivo: rechaza texto libre y payload desconocido.
        assert post(say(OWNER_CHAT, "Posadas")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 0
        assert post(press(OWNER_CHAT, "dlg:o:inexistente")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 0
        assert post(press(OWNER_CHAT, "dlg:o:posadas")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 1

        # Paso fecha: rechaza texto libre, fecha imposible, fecha pasada y botón viejo.
        for bad in ("mañana", "31/02/2027", "01/05", "01/01/2020"):
            assert post(say(OWNER_CHAT, bad)) == 200
            assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 1
        assert post(press(OWNER_CHAT, "dlg:o:posadas")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 1
        assert post(say(OWNER_CHAT, "15/06/2027")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 2

        # Paso texto corto: rechaza botón viejo y texto demasiado largo.
        assert post(press(OWNER_CHAT, "dlg:o:posadas")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 2
        assert post(say(OWNER_CHAT, "x" * 200)) == 200
        assert "máximo" in texts(providers)[-1].lower()
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 2
        assert post(say(OWNER_CHAT, "Obras")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 3

        # Paso confirmar: rechaza texto libre sin encolar nada.
        assert post(say(OWNER_CHAT, "sí")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 3
        assert not OwnerChangeRequest.objects.using("owner").exists()
    finally:
        reset_registry()


def test_dialog_rejects_date_outside_calendar_vigencia(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """F2/AC-01: `horarios/calendario.yaml` del template de `bus` vence el
    31/08/2027; una fecha futura pero fuera de esa vigencia no avanza el
    diálogo y responde con el error de vigencia."""
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200
        assert post(press(OWNER_CHAT, "dlg:o:posadas")) == 200

        assert post(say(OWNER_CHAT, "01/09/2027")) == 200
        assert "calendario del negocio" in texts(providers)[-1].lower()
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 1

        assert post(say(OWNER_CHAT, "15/06/2027")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).step == 2
    finally:
        reset_registry()


def test_dialog_bus_anular_pueblo_confirmation_lists_lineas_afectadas(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """F8/AC-02: Posadas tiene dos líneas (`posadas-cordoba`,
    `posadas-cordoba-directo`); el resumen de confirmación las nombra."""
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200
        assert post(press(OWNER_CHAT, "dlg:o:posadas")) == 200
        assert post(say(OWNER_CHAT, "15/06/2027")) == 200
        assert post(say(OWNER_CHAT, "Feria local")) == 200

        summary = texts(providers)[-1]
        assert "Posadas – Córdoba" in summary
        assert "Directo Posadas–Córdoba" in summary
    finally:
        reset_registry()


class _SynthConfig(BaseModel):
    pass


def _synthetic_pack(name: str, actions: tuple[OwnerAction, ...]) -> Pack:
    return Pack(
        name=name,
        config_schema=_SynthConfig,
        state_version=1,
        handle_message=lambda ctx, msg: PackResult(),
        owner_actions=actions,
    )


def _synth_doc(slug: str, pack_name: str) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid7()),
        "slug": slug,
        "name": slug.title(),
        "timezone": "Europe/Madrid",
        "pack": pack_name,
        "config": {},
        "status": "active",
        "demo": {"description": "Demo sintética"},
    }


def test_dialog_handles_pack_owner_action_error_cleanly(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    def failing_apply(ctx: PackContext, answers: OwnerActionAnswers) -> OwnerActionWrite:
        raise OwnerActionError("Ya existe un especial para ese día.")

    action = OwnerAction(
        id="fail-act",
        title="Acción con error",
        steps=(
            OwnerActionDateStep(label="¿Qué día?"),
            OwnerActionConfirmStep(label="¿Confirmas?"),
        ),
        apply=failing_apply,
    )
    _seed_bus(
        monkeypatch,
        _synth_doc("demo-fail", "synthfail"),
        extra_packs={"synthfail": _synthetic_pack("synthfail", (action,))},
    )
    link("demo-fail")
    try:
        assert post(press(OWNER_CHAT, "act:synthfail:fail-act")) == 200
        assert post(say(OWNER_CHAT, "20/06/2027")) == 200
        assert post(press(OWNER_CHAT, "dlg:ok")) == 200
        assert "Ya existe un especial" in texts(providers)[-1]
        assert not OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()
        assert not OwnerChangeRequest.objects.using("owner").exists()
    finally:
        reset_registry()


def test_dialog_paginates_target_options_over_max_list_rows(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    many_options = [
        OwnerActionOption(id=f"opt-{i:02d}", title=f"Opción {i:02d}") for i in range(15)
    ]
    action = OwnerAction(
        id="paged-act",
        title="Muchos objetivos",
        steps=(
            OwnerActionTargetStep(label="Elige uno", options=lambda ctx: many_options),
            OwnerActionTextStep(label="Nota", max_length=40),
            OwnerActionConfirmStep(label="¿Confirmas?"),
        ),
        apply=lambda ctx, ans: OwnerActionWrite(
            "data", f"especiales/dueno-{ans.target}.yaml", "ok: true\n"
        ),
    )
    _seed_bus(
        monkeypatch,
        _synth_doc("demo-paged", "synthpaged"),
        extra_packs={"synthpaged": _synthetic_pack("synthpaged", (action,))},
    )
    link("demo-paged")
    try:
        assert post(press(OWNER_CHAT, "act:synthpaged:paged-act")) == 200
        page0 = _last_buttons(providers)
        assert len(page0) == MAX_LIST_ROWS  # 8 opciones + Siguiente + Cancelar
        assert any(pid == "dlg:p:1" for pid, _ in page0)

        assert post(press(OWNER_CHAT, "dlg:p:1")) == 200
        page1 = _last_buttons(providers)
        assert len(page1) <= MAX_LIST_ROWS
        assert any(pid == "dlg:o:opt-12" for pid, _ in page1)
        assert any(pid == "dlg:p:0" for pid, _ in page1)

        assert post(press(OWNER_CHAT, "dlg:o:opt-12")) == 200
        assert post(say(OWNER_CHAT, "Prueba")) == 200
        assert post(press(OWNER_CHAT, "dlg:ok")) == 200

        req = OwnerChangeRequest.objects.using("owner").get()
        assert req.target == "opt-12"
        assert req.special_id == "dueno-opt-12"
    finally:
        reset_registry()


def test_dialog_handles_empty_target_options_without_blocking(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    action = OwnerAction(
        id="empty-act",
        title="Sin opciones",
        steps=(
            OwnerActionTargetStep(label="Elige", options=lambda ctx: []),
            OwnerActionConfirmStep(label="¿Confirmas?"),
        ),
        apply=lambda ctx, ans: OwnerActionWrite("data", "especiales/x.yaml", "x: 1\n"),
    )
    _seed_bus(
        monkeypatch,
        _synth_doc("demo-empty", "synthempty"),
        extra_packs={"synthempty": _synthetic_pack("synthempty", (action,))},
    )
    link("demo-empty")
    try:
        assert post(press(OWNER_CHAT, "act:synthempty:empty-act")) == 200
        assert "no hay opciones" in texts(providers)[-1].lower()
        assert not OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()
    finally:
        reset_registry()


# ── Multi-tenant (AC-09) ───────────────────────────────────────────────────


def test_dialog_multi_tenant_asks_which_business_and_applies_only_to_chosen(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    _seed_bus(
        monkeypatch,
        _bus_doc("demo-bus-a", "Bus Norte"),
        _bus_doc("demo-bus-b", "Bus Sur"),
    )
    link("demo-bus-a")
    link("demo-bus-b")
    tenant_a = get_registry().by_slug["demo-bus-a"]
    tenant_b = get_registry().by_slug["demo-bus-b"]
    try:
        assert post(press(OWNER_CHAT, "act:bus:bus-horario-normal")) == 200
        state = OwnerDialogState.objects.get(chat_id=OWNER_CHAT)
        assert state.tenant_id is None
        buttons = _last_buttons(providers)
        assert any(pid == f"dlg:t:{tenant_a.id.hex}" for pid, _ in buttons)
        assert any(pid == f"dlg:t:{tenant_b.id.hex}" for pid, _ in buttons)

        # Texto libre o negocio inexistente no avanza.
        assert post(say(OWNER_CHAT, "Bus Sur")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).tenant_id is None
        assert post(press(OWNER_CHAT, "dlg:t:00000000000000000000000000000000")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).tenant_id is None

        # Elegir Bus Sur y completar el diálogo.
        assert post(press(OWNER_CHAT, f"dlg:t:{tenant_b.id.hex}")) == 200
        assert OwnerDialogState.objects.get(chat_id=OWNER_CHAT).tenant_id == tenant_b.id
        assert post(say(OWNER_CHAT, "01/05/2027")) == 200
        assert post(press(OWNER_CHAT, "dlg:ok")) == 200

        reqs = list(OwnerChangeRequest.objects.using("owner").all())
        assert len(reqs) == 1
        assert reqs[0].tenant_id == tenant_b.id
    finally:
        reset_registry()


def test_dialog_multi_tenant_skips_business_choice_when_only_one_eligible(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    _seed_bus(
        monkeypatch,
        _bus_doc("demo-bus-a", "Bus Norte"),
        demo_tenant("demo-toy"),
    )
    link("demo-bus-a")
    link("demo-toy")
    bus_tenant = get_registry().by_slug["demo-bus-a"]
    try:
        assert post(press(OWNER_CHAT, "act:bus:bus-horario-normal")) == 200
        state = OwnerDialogState.objects.get(chat_id=OWNER_CHAT)
        assert state.tenant_id == bus_tenant.id
        assert "¿Qué día" in texts(providers)[-1]
    finally:
        reset_registry()


# ── Cancelación, interrupción y expiración (AC-05) ─────────────────────────


def test_dialog_cancel_by_button_and_text_restores_normal_menu(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        # Cancelar con botón.
        assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200
        assert post(press(OWNER_CHAT, "dlg:cancel")) == 200
        assert "cancelada" in texts(providers)[-1].lower()
        assert not OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()

        # El menú normal funciona tras cancelar.
        assert post(press(OWNER_CHAT, "owner:contact")) == 200
        assert "soporte@autobot.invalid" in texts(providers)[-1]

        # Cancelar escribiendo "cancelar" en mitad de un paso de texto/fecha.
        assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200
        assert post(press(OWNER_CHAT, "dlg:o:posadas")) == 200
        assert post(say(OWNER_CHAT, "Cancelar")) == 200
        assert "cancelada" in texts(providers)[-1].lower()
        assert not OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()
    finally:
        reset_registry()


def test_dialog_interrupted_by_menu_button_executes_menu_option(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200
        assert OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()
        assert post(press(OWNER_CHAT, "owner:contact")) == 200
        assert not OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()
        assert "soporte@autobot.invalid" in texts(providers)[-1]
    finally:
        reset_registry()


def test_dialog_expired_state_does_not_block_chat(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        # 1. Diálogo caducado + texto normal → limpia estado y muestra menú sin error.
        assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200
        OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        assert post(say(OWNER_CHAT, "hola")) == 200
        assert not OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()
        assert "Autobuses Uno" in texts(providers)[-1]

        # 2. Diálogo caducado + botón antiguo del diálogo → avisa caducidad y muestra menú.
        assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200
        OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        assert post(press(OWNER_CHAT, "dlg:o:posadas")) == 200
        assert not OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()
        assert "caducó" in texts(providers)[-1].lower()
    finally:
        reset_registry()


# ── Reintentos de Telegram y sin transacción abierta (C-04) ────────────────


def test_dialog_retry_after_telegram_429_on_confirm_does_not_duplicate_request(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    from autobot.runtime import notifications

    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        assert post(press(OWNER_CHAT, "act:bus:bus-horario-normal")) == 200
        assert post(say(OWNER_CHAT, "01/05/2027")) == 200

        real_deliver = notifications.deliver
        monkeypatch.setattr(inbox, "deliver", lambda *a, **k: RetryLater())
        receive(press(OWNER_CHAT, "dlg:ok"))
        event = OwnerEvent.objects.get(status="pending")
        with pytest.raises(TransientError):
            inbox.handle_owner_event(event.id)

        # Ya se registró exactamente una petición y el evento sigue pending para reintento.
        assert OwnerChangeRequest.objects.using("owner").count() == 1
        assert not OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()
        assert OwnerEvent.objects.get(id=event.id).status == OwnerEvent.Status.PENDING

        # Reintento del worker: entrega la respuesta sin crear una segunda petición.
        monkeypatch.setattr(inbox, "deliver", real_deliver)
        inbox.handle_owner_event(event.id)
        assert OwnerChangeRequest.objects.using("owner").count() == 1
        assert OwnerEvent.objects.get(id=event.id).status == OwnerEvent.Status.DONE
        assert OwnerEvent.objects.get(id=event.id).payload == {}
        assert "registrado" in texts(providers)[-1].lower()
    finally:
        reset_registry()


def test_dialog_never_holds_db_transaction_open_during_telegram_deliver(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    from autobot.runtime import notifications

    real_deliver = notifications.deliver
    in_tx: list[bool] = []

    def spy_deliver(*args: Any, **kwargs: Any) -> Any:
        in_tx.append(connections["default"].in_atomic_block)
        return real_deliver(*args, **kwargs)

    monkeypatch.setattr(inbox, "deliver", spy_deliver)
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        assert post(press(OWNER_CHAT, "act:bus:bus-horario-normal")) == 200
        assert post(say(OWNER_CHAT, "01/05/2027")) == 200
        assert post(press(OWNER_CHAT, "dlg:ok")) == 200
        assert len(in_tx) == 3
        assert not any(in_tx)
    finally:
        reset_registry()


def test_dialog_never_logs_chat_id_or_reason(
    monkeypatch: pytest.MonkeyPatch, providers: Providers, caplog: pytest.LogCaptureFixture
) -> None:
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    secret_reason = "MotivoConfidencial12345"
    try:
        with caplog.at_level("DEBUG"):
            assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200
            assert post(press(OWNER_CHAT, "dlg:o:posadas")) == 200
            assert post(say(OWNER_CHAT, "15/06/2027")) == 200
            assert post(say(OWNER_CHAT, secret_reason)) == 200
            assert post(press(OWNER_CHAT, "dlg:ok")) == 200
        assert str(OWNER_CHAT) not in caplog.text
        assert secret_reason not in caplog.text
    finally:
        reset_registry()
