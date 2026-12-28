"""Tests de «Mis cambios» (listar y revertir cambios acotados) en el menú del dueño
(CHG-7.5, AC-04, AC-06, C-03, C-04, C-05).

Usa el mismo arnés de webhook real y base de datos real que `test_owner_bot.py` y
`test_owner_dialog.py`, verificando que listar y disparar la reversión corren como
`fp_app` sin abrir la conexión `"owner"` y que `worker-owner` deshace el cambio en el
dataset sin dejar el especial huérfano."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import PurePosixPath
from typing import Any

import pytest
from django.db import connections
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pytest_django import Settings

from autobot.channels.base import RetryLater
from autobot.owner import actions, inbox, menu
from autobot.runtime import notifications
from autobot.runtime.context import build_context
from autobot.runtime.jobs import OWNER_CHANGES, PROCESS_OWNER_CHANGE
from autobot.runtime.models import Channel, OwnerChangeRequest, OwnerDialogState, OwnerEvent
from autobot.tenancy.models import OwnerBoundedChange, Tenant, TenantDatasetVersion
from autobot.tenancy.registry import get_registry, reset_registry
from core.errors import TransientError
from core.limits import MAX_BUTTON_TITLE, MAX_ID_BYTES, MAX_LIST_ROWS, plan_sends
from packs.bus.owner_actions import anular_pueblo
from tests.helpers.integration import Providers, providers, wa_tenant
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
from tests.platform.owner.test_owner_dialog import _bus_doc, _last_buttons, _seed_bus
from tests.platform.owner.test_worker_owner import run_owner_worker

__all__ = ["providers"]

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]


@pytest.fixture(autouse=True)
def notify_bot(settings: Settings) -> Iterator[None]:
    settings.NOTIFY_BOT_TOKEN = "123:NOTIFY-TOKEN"
    settings.NOTIFY_BOT_WEBHOOK_SECRET = SECRET
    settings.OWNER_SUPPORT_EMAIL = "soporte@autobot.invalid"
    yield


def _apply_bus_change(
    slug: str,
    *,
    target: str = "posadas",
    fecha: date | None = None,
    reason: str = "Feria local",
    action: str = "bus-anular-pueblo",
) -> OwnerBoundedChange:
    fecha = fecha or (timezone.localdate() + timedelta(days=10))
    loaded = get_registry().by_slug[slug]
    ctx = build_context(loaded, Channel.MAIN, contact=None, state={}, event_id=None)
    write = anular_pueblo(ctx, target, fecha, reason)
    tenant = Tenant.objects.using("owner").get(slug=slug)
    special_id = PurePosixPath(write.path).stem
    return actions.apply(
        tenant,
        pack="bus",
        action=action,
        target=target,
        fecha=fecha,
        reason=reason,
        special_id=special_id,
        dataset=write.dataset,
        path=write.path,
        content=write.content,
    )


def test_mis_cambios_menu_option_shown_only_for_packs_with_owner_actions(
    monkeypatch: pytest.MonkeyPatch, providers: Providers, tenants: Any
) -> None:
    """«Mis cambios» aparece para packs con `owner_actions` (bus) y no altera el menú de
    packs sin acciones acotadas (AC-06), respetando siempre los límites comunes (C-03)."""
    assert len(menu.CHANGES_OPTION.id.encode()) <= MAX_ID_BYTES
    assert len(menu.CHANGES_OPTION.title) <= MAX_BUTTON_TITLE

    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        assert post(say(OWNER_CHAT, "hola")) == 200
        payloads = [pid for pid, _ in _last_buttons(providers)]
        assert menu.CHANGES_PAYLOAD in payloads
        chat = menu.OwnerChat(chat_id=OWNER_CHAT, tenants=[get_registry().by_slug["bus-uno"]])
        plan_sends(menu.menu_replies(chat, "Hola"), strict=True)
    finally:
        reset_registry()

    tenants(wa_tenant())
    link("wa", OWNER_CHAT + 1)
    assert post(say(OWNER_CHAT + 1, "hola")) == 200
    wa_payloads = [pid for pid, _ in _last_buttons(providers)]
    assert menu.CHANGES_PAYLOAD not in wa_payloads


def test_mis_cambios_empty_excludes_pending_past_reverted_and_other_tenants(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """Nunca lista peticiones todavía pendientes (`OwnerChangeRequest`), cambios pasados,
    cambios ya revertidos ni cambios de otro negocio."""
    _seed_bus(
        monkeypatch,
        _bus_doc("bus-uno", "Autobuses Uno", demo=False),
        _bus_doc("bus-otro", "Autobuses Otro", demo=False),
    )
    link("bus-uno")
    try:
        tenant_uno = Tenant.objects.using("owner").get(slug="bus-uno")
        # 1. Petición pendiente sin procesar por worker-owner.
        OwnerChangeRequest.objects.using("default").create(
            tenant_id=tenant_uno.id,
            kind=OwnerChangeRequest.Kind.APPLY,
            pack="bus",
            action="bus-anular-pueblo",
            target="posadas",
            date=timezone.localdate() + timedelta(days=5),
            reason="Pendiente",
            special_id="dueno-anular-posadas-pendiente",
            dataset="timetable",
            path="especiales/dueno-anular-posadas-pendiente.yaml",
            content="nombre: x\n",
        )
        # 2. Cambio pasado (ayer).
        _apply_bus_change(
            "bus-uno",
            target="posadas",
            fecha=timezone.localdate() - timedelta(days=1),
            reason="Pasado",
        )
        # 3. Cambio futuro ya revertido.
        reverted = _apply_bus_change(
            "bus-uno",
            target="posadas",
            fecha=timezone.localdate() + timedelta(days=7),
            reason="Revertido",
        )
        actions.revert(reverted)
        # 4. Cambio futuro vigente pero de otro negocio no vinculado a este chat.
        _apply_bus_change(
            "bus-otro",
            target="posadas",
            fecha=timezone.localdate() + timedelta(days=8),
            reason="Otro negocio",
        )

        with CaptureQueriesContext(connections["owner"]) as owner_queries:
            assert post(press(OWNER_CHAT, menu.CHANGES_PAYLOAD)) == 200
        assert len(owner_queries) == 0
        assert "no tienes cambios" in texts(providers)[-1].lower()
        # Devuelve el menú principal al no haber cambios que listar.
        payloads = [pid for pid, _ in _last_buttons(providers)]
        assert "owner:status" in payloads
    finally:
        reset_registry()


def test_mis_cambios_lists_active_and_reverts_via_worker_owner_without_owner_connection(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """AC-04 + C-04 + C-05: lista los cambios vigentes, pulsar una fila encola la
    reversión como `fp_app` sin abrir `"owner"` ni mantener transacción durante Telegram,
    y `worker-owner` elimina el especial del dataset sin dejarlo huérfano."""
    real_deliver = notifications.deliver
    in_tx: list[bool] = []

    def spy_deliver(*args: Any, **kwargs: Any) -> Any:
        in_tx.append(connections["default"].in_atomic_block)
        return real_deliver(*args, **kwargs)

    monkeypatch.setattr(inbox, "deliver", spy_deliver)

    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        fecha = timezone.localdate() + timedelta(days=12)
        change = _apply_bus_change("bus-uno", target="posadas", fecha=fecha, reason="Feria local")
        tenant = Tenant.objects.using("owner").get(slug="bus-uno")
        before = (
            TenantDatasetVersion.objects.using("owner")
            .filter(tenant=tenant, name="timetable")
            .order_by("-version")
            .first()
        )
        assert before is not None and change.path in before.files

        with CaptureQueriesContext(connections["owner"]) as owner_queries:
            assert post(press(OWNER_CHAT, menu.CHANGES_PAYLOAD)) == 200
            buttons = _last_buttons(providers)
            expected_payload = menu.revert_payload(change.id)
            assert [pid for pid, _ in buttons] == [expected_payload]
            body = texts(providers)[-1]
            assert fecha.strftime("%d/%m/%Y") in body
            assert "Feria local" in body

            # Pulsar el cambio encola la reversión como fp_app sin tocar `"owner"`.
            assert post(press(OWNER_CHAT, expected_payload)) == 200
            assert "reversión" in texts(providers)[-1].lower()

        assert len(owner_queries) == 0
        assert len(in_tx) == 2 and not any(in_tx)

        # El trabajo en Procrastinate solo lleva request_id y va en owner_changes.
        req = OwnerChangeRequest.objects.using("owner").get()
        assert req.tenant_id == tenant.id
        assert req.kind == OwnerChangeRequest.Kind.REVERT
        assert req.bounded_change_id == change.id
        assert req.status == OwnerChangeRequest.Status.PENDING

        with connections["owner"].cursor() as cursor:
            cursor.execute(
                "SELECT task_name, queue_name, args FROM procrastinate_jobs WHERE task_name = %s",
                [PROCESS_OWNER_CHANGE],
            )
            rows = cursor.fetchall()
        assert len(rows) == 1
        task_name, queue_name, args = rows[0]
        assert task_name == PROCESS_OWNER_CHANGE
        assert queue_name == OWNER_CHANGES
        parsed_args = json.loads(args) if isinstance(args, str) else args
        assert parsed_args == {"request_id": str(req.id)}

        # worker-owner procesa la reversión y el especial desaparece del dataset.
        run_owner_worker(concurrency=1)

        change.refresh_from_db(using="owner")
        assert change.reverted_at is not None
        after = (
            TenantDatasetVersion.objects.using("owner")
            .filter(tenant=tenant, name="timetable")
            .order_by("-version")
            .first()
        )
        assert after is not None
        assert after.version == before.version + 1
        assert change.path not in after.files

        # Volver a abrir «Mis cambios» ya no lo lista.
        assert post(press(OWNER_CHAT, menu.CHANGES_PAYLOAD)) == 200
        assert "no tienes cambios" in texts(providers)[-1].lower()
    finally:
        reset_registry()


def test_mis_cambios_lists_and_reverts_by_nombre_del_pueblo_not_its_id(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """F9: «Mis cambios» y la confirmación de reversión muestran el nombre del pueblo
    («Posadas»), no el id interno («posadas») que el pack guarda en `target`."""
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        fecha = timezone.localdate() + timedelta(days=11)
        change = _apply_bus_change("bus-uno", target="posadas", fecha=fecha, reason="Feria local")

        assert post(press(OWNER_CHAT, menu.CHANGES_PAYLOAD)) == 200
        buttons = _last_buttons(providers)
        assert buttons == [(menu.revert_payload(change.id), f"↩️ {fecha:%d/%m} · Posadas")]
        body = texts(providers)[-1]
        assert "Posadas" in body
        assert "posadas" not in body

        assert post(press(OWNER_CHAT, menu.revert_payload(change.id))) == 200
        revert_body = texts(providers)[-1]
        assert "Posadas" in revert_body
        assert "posadas" not in revert_body
    finally:
        reset_registry()


def test_mis_cambios_respects_max_list_rows_limit(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """Si hay más de `MAX_LIST_ROWS` cambios vigentes, lista como máximo `MAX_LIST_ROWS`
    respetando todos los límites comunes (C-03)."""
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        base = timezone.localdate() + timedelta(days=1)
        changes = [
            _apply_bus_change(
                "bus-uno",
                target="posadas",
                fecha=base + timedelta(days=i),
                reason=f"Motivo {i}",
            )
            for i in range(MAX_LIST_ROWS + 3)
        ]

        chat = menu.OwnerChat(chat_id=OWNER_CHAT, tenants=[get_registry().by_slug["bus-uno"]])
        outcome = menu.handle(chat, menu.CHANGES_PAYLOAD)
        assert outcome is not None
        plan_sends(outcome.replies, strict=True)

        assert post(press(OWNER_CHAT, menu.CHANGES_PAYLOAD)) == 200
        buttons = _last_buttons(providers)
        assert len(buttons) == MAX_LIST_ROWS
        expected_ids = [menu.revert_payload(c.id) for c in changes[:MAX_LIST_ROWS]]
        assert [pid for pid, _ in buttons] == expected_ids
    finally:
        reset_registry()


def test_mis_cambios_rejects_cross_tenant_past_reverted_and_invalid_payloads(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """No permite revertir cambios de otro negocio, pasados, ya revertidos o con payload
    mal formado."""
    _seed_bus(
        monkeypatch,
        _bus_doc("bus-uno", "Autobuses Uno", demo=False),
        _bus_doc("bus-otro", "Autobuses Otro", demo=False),
    )
    link("bus-uno")
    try:
        other_change = _apply_bus_change(
            "bus-otro", fecha=timezone.localdate() + timedelta(days=5), reason="Ajeno"
        )
        past_change = _apply_bus_change(
            "bus-uno", fecha=timezone.localdate() - timedelta(days=2), reason="Pasado"
        )
        reverted_change = _apply_bus_change(
            "bus-uno", fecha=timezone.localdate() + timedelta(days=6), reason="Ya revertido"
        )
        actions.revert(reverted_change)

        assert post(press(OWNER_CHAT, menu.revert_payload(other_change.id))) == 200
        assert "no existe" in texts(providers)[-1].lower()

        assert post(press(OWNER_CHAT, menu.revert_payload(past_change.id))) == 200
        assert "pasó" in texts(providers)[-1].lower()

        assert post(press(OWNER_CHAT, menu.revert_payload(reverted_change.id))) == 200
        assert "revertido" in texts(providers)[-1].lower()

        assert post(press(OWNER_CHAT, f"{menu.REVERT_PREFIX}no-es-un-id")) == 200

        assert OwnerChangeRequest.objects.using("owner").count() == 0
    finally:
        reset_registry()


def test_mis_cambios_retry_after_telegram_429_does_not_duplicate_revert_request(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """Si Telegram devuelve `RetryLater` tras pulsar revertir, el reintento reenvía la
    respuesta guardada sin encolar una segunda `OwnerChangeRequest`."""
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        change = _apply_bus_change("bus-uno", fecha=timezone.localdate() + timedelta(days=9))

        real_deliver = notifications.deliver
        monkeypatch.setattr(inbox, "deliver", lambda *a, **k: RetryLater())
        receive(press(OWNER_CHAT, menu.revert_payload(change.id)))
        event = OwnerEvent.objects.get(status="pending")
        with pytest.raises(TransientError):
            inbox.handle_owner_event(event.id)

        assert OwnerChangeRequest.objects.using("owner").count() == 1
        assert OwnerEvent.objects.get(id=event.id).status == OwnerEvent.Status.PENDING

        monkeypatch.setattr(inbox, "deliver", real_deliver)
        inbox.handle_owner_event(event.id)
        assert OwnerChangeRequest.objects.using("owner").count() == 1
        assert OwnerEvent.objects.get(id=event.id).status == OwnerEvent.Status.DONE
        assert OwnerEvent.objects.get(id=event.id).payload == {}
        assert "reversión" in texts(providers)[-1].lower()
    finally:
        reset_registry()


def test_mis_cambios_double_tap_while_pending_does_not_duplicate_revert_request(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """Pulsar dos veces la misma fila mientras la reversión está pendiente no encola una
    segunda petición."""
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        change = _apply_bus_change("bus-uno", fecha=timezone.localdate() + timedelta(days=9))
        payload = menu.revert_payload(change.id)

        assert post(press(OWNER_CHAT, payload)) == 200
        assert post(press(OWNER_CHAT, payload)) == 200
        assert OwnerChangeRequest.objects.using("owner").count() == 1
    finally:
        reset_registry()


def test_mis_cambios_multi_tenant_chat_lists_and_reverts_only_selected_tenant(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """En un chat conectado a dos negocios `bus`, lista los cambios vigentes de ambos y
    revertir uno solo afecta al negocio de ese cambio."""
    _seed_bus(
        monkeypatch,
        _bus_doc("demo-bus-a", "Bus Norte"),
        _bus_doc("demo-bus-b", "Bus Sur"),
    )
    link("demo-bus-a")
    link("demo-bus-b")
    try:
        change_a = _apply_bus_change(
            "demo-bus-a", fecha=timezone.localdate() + timedelta(days=3), reason="Feria Norte"
        )
        change_b = _apply_bus_change(
            "demo-bus-b", fecha=timezone.localdate() + timedelta(days=4), reason="Feria Sur"
        )

        assert post(press(OWNER_CHAT, menu.CHANGES_PAYLOAD)) == 200
        buttons = _last_buttons(providers)
        assert [pid for pid, _ in buttons] == [
            menu.revert_payload(change_a.id),
            menu.revert_payload(change_b.id),
        ]
        body = texts(providers)[-1]
        assert "Bus Norte" in body and "Bus Sur" in body

        assert post(press(OWNER_CHAT, menu.revert_payload(change_a.id))) == 200
        run_owner_worker(concurrency=1)

        change_a.refresh_from_db(using="owner")
        change_b.refresh_from_db(using="owner")
        assert change_a.reverted_at is not None
        assert change_b.reverted_at is None
    finally:
        reset_registry()


def test_mis_cambios_interrupts_open_dialog_cleanly(
    monkeypatch: pytest.MonkeyPatch, providers: Providers
) -> None:
    """Pulsar «Mis cambios» con un diálogo abierto lo cierra y muestra la lista."""
    _seed_bus(monkeypatch, _bus_doc("bus-uno", "Autobuses Uno", demo=False))
    link("bus-uno")
    try:
        assert post(press(OWNER_CHAT, "act:bus:bus-anular-pueblo")) == 200
        assert OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()

        assert post(press(OWNER_CHAT, menu.CHANGES_PAYLOAD)) == 200
        assert not OwnerDialogState.objects.filter(chat_id=OWNER_CHAT).exists()
        assert "no tienes cambios" in texts(providers)[-1].lower()
    finally:
        reset_registry()
