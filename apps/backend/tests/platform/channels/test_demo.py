"""The demo bot's Telegram door and its business selector, with the toy pack, the
real database and Telegram answered by a mock transport. Covers who may use it (the
closed `DEMO_TELEGRAM_USERS` list), picking and switching demo businesses, businesses
that stop being available, and the isolation of demo doors: never a real tenant's main
channel, and the owner's notices reach it like a real tenant's. The WhatsApp door
(always off in this file, since its settings are never configured here) has its own
scenarios in test_demo_whatsapp.py."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from django.test import Client
from pytest_django import Settings

from autobot.channels.demo import selector
from autobot.channels.demo.doors import door
from autobot.channels.ratelimit import WindowLimiter
from autobot.runtime.models import (
    Contact,
    DemoEvent,
    DemoInvite,
    InboundEvent,
    Notification,
    OutboundMessage,
)
from autobot.tenancy.registry import reset_registry
from tests.helpers.integration import (
    TELEGRAM_DEMO_URL,
    Providers,
    demo_tenant,
    drain,
    jobs,
    providers,
    tg_tenant,
    wa_tenant,
)

__all__ = ["providers"]  # re-exported fixture

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]

USER = 1  # in DEMO_TELEGRAM_USERS
STRANGER = 222
SECRET = "t" * 32
URL = TELEGRAM_DEMO_URL
_ids = iter(range(900_000_001, 999_999_999))


@pytest.fixture(autouse=True)
def demo_door(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(selector, "refusals", WindowLimiter(limit=3, window_s=3600))
    settings.DEMO_TELEGRAM_TOKEN = "999:TEST-TOKEN"
    settings.DEMO_TELEGRAM_WEBHOOK_SECRET = SECRET
    settings.DEMO_TELEGRAM_USERS = frozenset({USER})
    door.cache_clear()
    yield
    door.cache_clear()


def user(user_id: int) -> dict[str, Any]:
    return {"id": user_id, "is_bot": False, "first_name": "Tester"}


def say(user_id: int, text: str) -> int:
    update = {
        "update_id": next(_ids),
        "message": {
            "message_id": 1,
            "from": user(user_id),
            "chat": {"id": user_id, "type": "private"},
            "date": 1791194400,
            "text": text,
        },
    }
    return post(update)


def press(user_id: int, data: str) -> int:
    update = {
        "update_id": next(_ids),
        "callback_query": {
            "id": f"cb{next(_ids)}",
            "from": user(user_id),
            "message": {"message_id": 2, "chat": {"id": user_id, "type": "private"}, "date": 1},
            "chat_instance": "1",
            "data": data,
        },
    }
    return post(update)


def post(update: dict[str, Any], secret: str = SECRET) -> int:
    response = Client().post(
        URL,
        data=json.dumps(update).encode(),
        content_type="application/json",
        headers={"X-Telegram-Bot-Api-Secret-Token": secret},
    )
    drain()
    return response.status_code


def demo(slug: str = "demo-toy", **changes: Any) -> dict[str, Any]:
    return demo_tenant(slug, **changes)


# ── Webhook ───────────────────────────────────────────────────────────────


def test_webhook_checks_and_stores_once(
    tenants: Any, providers: Providers, settings: Settings
) -> None:
    tenants(demo("wa"))
    update: dict[str, Any] = {
        "update_id": 5,
        "message": {
            "message_id": 1,
            "from": user(USER),
            "chat": {"id": USER, "type": "private"},
            "date": 1,
            "text": "hola",
        },
    }
    assert post(update, secret="x" * 32) == 401
    assert post(update) == 200
    assert post(update) == 200  # Telegram retried
    assert DemoEvent.objects.using("owner").count() == 1
    group = {
        **update,
        "update_id": 6,
        "message": {**update["message"], "chat": {"id": -5, "type": "group"}},
    }
    assert post(group) == 200
    assert DemoEvent.objects.using("owner").count() == 1  # groups are not even stored

    settings.DEMO_TELEGRAM_WEBHOOK_SECRET = ""
    door.cache_clear()
    assert post(update) == 404  # webhook off without its secret


def test_the_route_job_has_only_ids_and_a_hashed_lock(
    tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenants(demo("wa"))
    monkeypatch.setattr(selector, "route_demo_event", lambda event_id: None)
    say(USER, "hola")
    (job,) = [j for j in jobs() if j[0] == "route_demo_event"]
    (event,) = DemoEvent.objects.using("owner").all()
    lock = job[1] or ""
    assert job[2] == {"event_id": str(event.id)} and lock.startswith("demo:")
    assert str(USER) not in lock


# ── Permissions and the list ───────────────────────────────────────────────


def test_a_user_without_access_is_refused(tenants: Any, providers: Providers) -> None:
    tenants(demo("wa"))
    say(STRANGER, "/start")
    assert providers.texts(STRANGER) == [selector.NO_ACCESS_TEXT]
    assert not InboundEvent.objects.using("owner").exists()


def test_a_user_without_access_is_refused_only_a_few_times(
    tenants: Any, providers: Providers
) -> None:
    tenants(demo("wa"))
    for _ in range(5):
        say(STRANGER, "hola")
    assert providers.texts(STRANGER) == [selector.NO_ACCESS_TEXT] * 3
    assert set(DemoEvent.objects.using("owner").values_list("status", flat=True)) == {"done"}


def test_an_allowed_user_sees_the_list(tenants: Any, providers: Providers) -> None:
    tenants(demo("wa"))
    say(USER, "hola")  # no business picked yet: the list
    assert providers.buttons(USER) == ["fp_select:wa", "fp_page:0"]


def test_unavailable_businesses_are_not_listed(tenants: Any, providers: Providers) -> None:
    """Unlike the retired test bot, a demo tenant with a calendar-needing pack is
    available like any other: it has its own `config.calendar_id` (ADR-006). Only
    `degraded` and non-`active` (e.g. `paused`, while its setup finishes) are kept out."""
    tenants(
        demo("wa"),
        demo("bad", config={"colors": 1}),
        demo("paused", status="paused"),
    )
    say(USER, "/start")
    assert providers.buttons(USER) == ["fp_select:wa", "fp_page:0"]


def test_a_paused_business_is_not_selectable(tenants: Any, providers: Providers) -> None:
    doc = demo("paused", status="paused")
    tenants(doc)
    say(USER, "/start")
    assert providers.texts(USER) == [selector.NONE_AVAILABLE_TEXT]  # only "paused" exists
    press(USER, f"fp_select:{doc['slug']}")
    assert providers.texts(USER)[-1] == (
        f"{selector.NOT_AVAILABLE_TEXT}\n\n{selector.NONE_AVAILABLE_TEXT}"
    )


def test_the_list_is_paginated(tenants: Any, providers: Providers) -> None:
    tenants(*[demo(f"t{i:02d}") for i in range(10)])
    say(USER, "/start")
    first = providers.buttons(USER)
    assert len(first) == 10 and first[-2:] == ["fp_page:1", "fp_page:0"]
    press(USER, "fp_page:1")
    assert providers.buttons(USER) == ["fp_select:t08", "fp_select:t09", "fp_page:0"]


def test_a_real_business_never_appears(tenants: Any, providers: Providers) -> None:
    tenants(demo("wa"), wa_tenant("real"))
    say(USER, "/start")
    assert providers.buttons(USER) == ["fp_select:wa", "fp_page:0"]


# ── Picking and talking ───────────────────────────────────────────────────


def test_pick_a_business_then_talk_to_it(tenants: Any, providers: Providers) -> None:
    tenants(demo("wa"))
    say(USER, "/start")
    press(USER, "fp_select:wa")
    texts = providers.texts(USER)
    assert texts[-2] == "Demo · Wa. Escribe /negocio para cambiar."
    assert "¿Qué quieres hacer?" in texts[-1]  # the pack's menu, after the synthetic `menu`
    assert providers.buttons(USER) == ["greet", "color", "fail"]
    synthetic = InboundEvent.objects.using("owner").get(provider_event_id__startswith="select:")
    assert synthetic.channel == "demo_tg" and synthetic.status == "done"

    press(USER, "greet")  # forwarded to the tenant's demo_tg channel
    assert providers.texts(USER)[-1] == "¿Cómo te llamas?"
    contact = Contact.objects.using("owner").get()
    assert (contact.channel, contact.external_id, contact.phone_e164) == (
        "demo_tg",
        str(USER),
        None,
    )
    # The selector answered its own buttons; the pack's buttons were answered by process_event.
    acks = [
        b["callback_query_id"] for w, b in providers.telegram if w.endswith("answerCallbackQuery")
    ]
    assert len(acks) == 2


def test_negocio_shows_the_list_again(tenants: Any, providers: Providers) -> None:
    tenants(demo("wa"), demo("other"))
    say(USER, "/start")
    press(USER, "fp_select:wa")
    events = InboundEvent.objects.using("owner").count()
    say(USER, "/negocio")
    assert providers.buttons(USER) == ["fp_select:other", "fp_select:wa", "fp_page:0"]
    assert InboundEvent.objects.using("owner").count() == events  # not forwarded
    press(USER, "fp_select:other")
    assert providers.texts(USER)[-2].startswith("Demo · Other.")


def test_a_business_that_stops_being_available(
    tenants: Any, providers: Providers, tmp_path: Any
) -> None:
    doc = demo("wa")
    tenants(doc)
    say(USER, "/start")
    press(USER, "fp_select:wa")
    # A deploy breaks its config: degraded.
    from tests.platform.tenancy.helpers import seed_db

    seed_db({**doc, "config": {"colors": 1}})
    reset_registry()
    say(USER, "hola")
    # Merged into one message by plan_sends; no business left to list.
    assert providers.texts(USER)[-1] == (
        f"{selector.NOT_AVAILABLE_TEXT}\n\n{selector.NONE_AVAILABLE_TEXT}"
    )


def test_a_retry_of_the_same_event_does_not_repeat_the_answer(
    tenants: Any, providers: Providers
) -> None:
    tenants(demo("wa"))
    say(USER, "/start")
    (event,) = DemoEvent.objects.using("owner").all()
    before = len(providers.texts(USER))
    selector.route_demo_event(event.id)  # already done: must answer nothing more
    assert len(providers.texts(USER)) == before


# ── Isolation of the demo doors ─────────────────────────────────────────────


def test_a_demo_tenant_never_uses_a_real_channel(tenants: Any, providers: Providers) -> None:
    """Everything goes through the demo bot's own credentials, nothing through Meta,
    even a proactive message."""
    tenants(demo("wa"))
    say(USER, "/start")
    press(USER, "fp_select:wa")
    press(USER, "color")
    press(USER, "pick_1")  # replies and a SendProactive to this contact
    assert providers.meta == []
    proactive = OutboundMessage.objects.using("owner").get(kind="proactive")
    assert (proactive.channel, proactive.status) == ("demo_tg", "sent")
    assert providers.texts(USER)[-1] == "Gracias por elegir Verde. ¿Te ha gustado?"
    assert all(where.startswith("999:TEST-TOKEN/") for where, _ in providers.telegram)


def test_owner_notices_from_a_demo_tenant_reach_its_owner(
    tenants: Any, providers: Providers
) -> None:
    tenants(demo("wa", owner={"notify": ["greeted"]}))
    say(USER, "/start")
    press(USER, "fp_select:wa")
    press(USER, "greet")
    say(USER, "Lucía")
    (row,) = Notification.objects.using("owner").all()
    assert (row.audience, row.text) == ("owner", "Nuevo saludo de Lucía")
    notify = [j for j in jobs() if j[0] == "send_notification"]
    assert [j[2]["notification_id"] for j in notify] == [str(row.id)]


def test_a_telegram_main_business_is_not_reachable_through_the_demo_bot(
    tenants: Any, providers: Providers
) -> None:
    """A demo tenant never uses a business's own bot (its encrypted bot_token)."""
    tenants(demo("wa"), tg_tenant("tg"))
    say(USER, "/start")
    press(USER, "fp_select:wa")
    press(USER, "color")
    press(USER, "pick_0")
    assert providers.texts(USER)[-1] == "Gracias por elegir Rojo. ¿Te ha gustado?"
    assert providers.texts(USER, token="123:ABC-token") == []
    assert all(where.startswith("999:TEST-TOKEN/") for where, _ in providers.telegram)


# ── Hardening: NUL, strangers, limits, lost replies ───────────────────────


def test_a_nul_in_a_signed_demo_update_is_stored_clean(tenants: Any, providers: Providers) -> None:
    tenants(demo("wa"))
    assert say(USER, "ho\x00la") == 200  # not a 503 forever
    event = DemoEvent.objects.using("owner").get()
    assert "\\u0000" not in json.dumps(event.payload)


def test_a_database_data_error_is_dropped_with_200_not_retried_forever(
    tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.db import DataError

    def refuse(*args: object) -> bool:
        raise DataError("unsupported Unicode escape sequence")

    monkeypatch.setattr("autobot.channels.demo.views.store_event", refuse)
    assert say(USER, "hola") == 200


def test_nothing_of_a_stranger_is_kept_after_the_refusal(
    tenants: Any, providers: Providers
) -> None:
    tenants(demo("wa"))
    say(STRANGER, "hola")
    assert providers.texts(STRANGER) == [selector.NO_ACCESS_TEXT]
    event = DemoEvent.objects.using("owner").get()
    assert event.status == "done" and event.payload == {}


def test_a_person_over_the_event_limit_is_dropped_before_saving(
    tenants: Any, providers: Providers
) -> None:
    tenants(demo("wa"))
    for _ in range(selector.EVENTS_PER_MINUTE + 5):
        assert say(USER, "hola") == 200
    assert DemoEvent.objects.using("owner").count() == selector.EVENTS_PER_MINUTE


def test_strangers_over_the_global_limit_are_dropped_before_saving(
    tenants: Any, providers: Providers
) -> None:
    tenants(demo("wa"))
    for i in range(selector.STRANGER_EVENTS_PER_MINUTE + 5):
        assert say(10_000 + i, "hola") == 200  # a different person each time
    assert DemoEvent.objects.using("owner").count() == selector.STRANGER_EVENTS_PER_MINUTE
    assert say(USER, "/start") == 200  # people with access are not affected
    assert DemoEvent.objects.using("owner").count() == selector.STRANGER_EVENTS_PER_MINUTE + 1


def test_the_event_that_redeems_a_code_does_not_keep_it(tenants: Any, providers: Providers) -> None:
    tenants(demo("wa"))
    DemoInvite.objects.using("owner").create(code="CODE1234AB", max_uses=1, created_by="t")
    assert say(STRANGER, "/start CODE1234AB") == 200
    event = DemoEvent.objects.using("owner").get()
    assert event.status == "done" and event.payload == {}
    assert "CODE1234AB" not in json.dumps(providers.telegram)
    assert providers.texts(STRANGER) and selector.NO_ACCESS_TEXT not in providers.texts(STRANGER)


def test_a_reply_that_certainly_was_not_sent_is_retried_without_repeating_the_notice(
    tenants: Any, providers: Providers, monkeypatch: pytest.MonkeyPatch
) -> None:
    from autobot.channels.adapters import TELEGRAM
    from autobot.channels.base import RetryLater
    from core.errors import TransientError

    tenants(demo("wa"))
    real_send = TELEGRAM.send
    failures = [RetryLater()]

    def flaky(*args: Any, **kwargs: Any) -> Any:
        return failures.pop() if failures else real_send(*args, **kwargs)

    monkeypatch.setattr(TELEGRAM, "send", flaky)
    update = {
        "update_id": 7,
        "message": {
            "message_id": 1,
            "from": user(USER),
            "chat": {"id": USER, "type": "private"},
            "date": 1791194400,
            "text": "/start",
        },
    }
    response = Client().post(
        URL,
        data=json.dumps(update).encode(),
        content_type="application/json",
        headers={"X-Telegram-Bot-Api-Secret-Token": SECRET},
    )
    assert response.status_code == 200
    event = DemoEvent.objects.using("owner").get()
    with pytest.raises(TransientError):  # the list was not sent: the job is retried
        selector.route_demo_event(event.id)
    assert DemoEvent.objects.using("owner").get().status == "pending"
    assert providers.texts(USER) == []
    selector.route_demo_event(event.id)  # the retry
    assert DemoEvent.objects.using("owner").get().status == "done"
    assert len(providers.texts(USER)) == 1


def test_a_failed_demo_notice_is_retried_and_never_duplicated(
    tenants: Any, providers: Providers, monkeypatch: pytest.MonkeyPatch
) -> None:
    from autobot.channels.adapters import TELEGRAM
    from autobot.channels.base import RetryLater
    from core.errors import TransientError

    tenants(demo("wa"))
    say(USER, "/start")
    real_send = TELEGRAM.send
    failures = [RetryLater()]

    def flaky(*args: Any, **kwargs: Any) -> Any:
        return failures.pop() if failures else real_send(*args, **kwargs)

    monkeypatch.setattr(TELEGRAM, "send", flaky)
    Client().post(
        URL,
        data=json.dumps(
            {
                "update_id": 8,
                "callback_query": {
                    "id": "cb8",
                    "from": user(USER),
                    "message": {
                        "message_id": 2,
                        "chat": {"id": USER, "type": "private"},
                        "date": 1,
                    },
                    "chat_instance": "1",
                    "data": "fp_select:wa",
                },
            }
        ).encode(),
        content_type="application/json",
        headers={"X-Telegram-Bot-Api-Secret-Token": SECRET},
    )
    event = DemoEvent.objects.using("owner").get(provider_event_id="8")
    with pytest.raises(TransientError):
        selector.route_demo_event(event.id)  # nothing sent, nothing picked yet
    selector.route_demo_event(event.id)
    drain()
    notices = [t for t in providers.texts(USER) if t.startswith("Demo · ")]
    assert len(notices) == 1


def test_a_database_failure_storing_a_demo_update_is_503(
    tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.db import OperationalError

    def down(*args: object) -> bool:
        raise OperationalError("connection refused")

    tenants(demo("wa"))
    monkeypatch.setattr("autobot.channels.demo.views.store_event", down)
    assert say(USER, "hola") == 503


def test_the_demo_update_is_stored_with_short_local_limits(
    tenants: Any, providers: Providers, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The demo door's insert has the webhook limits as a local setting of its own
    transaction, and the connection keeps the role's limits afterwards."""
    from django.db import connections

    from autobot.runtime.queue import enqueue as real_enqueue

    def show() -> str:
        with connections["default"].cursor() as cursor:
            cursor.execute("SHOW statement_timeout")
            value: str = cursor.fetchone()[0]
            return value

    tenants(demo("wa"))
    seen: list[str] = []

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(show())
        return real_enqueue(*args, **kwargs)

    monkeypatch.setattr("autobot.channels.demo.selector.enqueue", spy)
    before = show()
    assert say(USER, "hola") == 200
    assert seen == ["5s"]
    assert show() == before
