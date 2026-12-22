"""System endpoint against fake host files and patched external health checks."""

import json
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from django.core.cache import cache
from django.db import connections

from autobot.ops.models import SystemSample
from autobot.panel.services import system
from autobot.panel.services.system import tls_days_left
from autobot.runtime.models import Contact, InboundEvent, OutboundMessage
from autobot.tenancy.models import Tenant
from tests.platform.panel.conftest import get

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "owner"])
NOW = datetime(2026, 11, 4, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def clean_workers() -> Iterator[None]:
    # Procrastinate's unmanaged tables are excluded from Django's test flush.
    with connections["owner"].cursor() as db:
        db.execute("DELETE FROM procrastinate_workers")
    yield
    with connections["owner"].cursor() as db:
        db.execute("DELETE FROM procrastinate_workers")


@pytest.mark.usefixtures("clean_jobs")
def test_system_endpoint(
    authed_client: Any, tmp_path: Path, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from autobot.ops import system as host
    from autobot.ops.actions import queue_app

    settings.OPS_STATE_DIR = tmp_path
    settings.PUBLIC_URL = ""
    settings.RELEASE_SHA = "abc123"
    settings.VICTORIALOGS_URL = "http://logs.test"
    monkeypatch.setattr(host, "PROC", tmp_path)
    (tmp_path / "stat").write_text("cpu 100 0 100 700 0 0 0 0\n")
    (tmp_path / "meminfo").write_text("MemTotal: 1000 kB\nMemAvailable: 250 kB\n")
    (tmp_path / "loadavg").write_text("0.5 1 2\n")
    (tmp_path / "uptime").write_text("123 1\n")
    monkeypatch.setattr(
        time, "sleep", lambda _: (tmp_path / "stat").write_text("cpu 200 0 200 800 0 0 0 0\n")
    )
    monkeypatch.setattr(host, "disk", lambda: 42.0)
    seen = []

    def health(url: str, **kwargs: Any) -> httpx.Response:
        seen.append((url, kwargs))
        return httpx.Response(200)

    monkeypatch.setattr("autobot.panel.services.system.httpx.get", health)
    (tmp_path / "backup.json").write_text(
        json.dumps(
            {"finished_at": (NOW - timedelta(hours=9)).isoformat(), "ok": True, "dump_bytes": 100}
        )
    )
    (tmp_path / "deploys.jsonl").write_text('{"sha":"old"}\ninvalid\n{"sha":"new"}\n')
    for at in (NOW - timedelta(days=5), NOW - timedelta(hours=1), NOW + timedelta(hours=1)):
        SystemSample.objects.using("owner").create(taken_at=at, db_bytes=100)
    job = queue_app().configure_task("ops_check", queue="ops").defer()
    with connections["owner"].cursor() as db:
        db.execute(
            "UPDATE procrastinate_events SET at=%s WHERE job_id=%s AND type='deferred'",
            [NOW - timedelta(minutes=3), job],
        )
        for _ in range(5):  # the five workers
            db.execute(
                "INSERT INTO procrastinate_workers(last_heartbeat) VALUES (%s)",
                [NOW - timedelta(seconds=61)],
            )
    with patch("autobot.panel.services.system.timezone.now", return_value=NOW):
        response = get(authed_client, "system")
    assert response.status_code == 200, response.content
    data = response.json()
    assert data["machine"]["cpu_pct"] == pytest.approx(200 / 3)
    assert data["machine"]["mem_used_pct"] == 75
    assert data["machine"]["load1"] == 0.5
    assert data["machine"]["uptime_s"] == 123
    assert data["machine"]["disk_used_pct"] == 42
    assert len(data["samples"]) == 1
    assert data["backup"]["stale"]
    assert data["services"] == dict(worker=False, db=True, victorialogs=True)
    assert data["database"]["bytes"] > 0 and len(data["database"]["tables"]) == 5
    assert data["queues"] == [
        {
            "queue_name": "ops",
            "pending": 1,
            "oldest": (NOW - timedelta(minutes=3)).isoformat().replace("+00:00", "Z"),
            "age_s": 180,
            "running": 0,
            "running_age_s": None,
        }
    ]
    assert [row["sha"] for row in data["deploys"]] == ["new", "old"]
    assert data["release"] == "abc123"
    assert seen == [("http://logs.test/health", {"timeout": 5})]
    # Three workers alive and one dead is still not green.
    with connections["owner"].cursor() as db:
        db.execute(
            "UPDATE procrastinate_workers SET last_heartbeat=%s"
            " WHERE id != (SELECT min(id) FROM procrastinate_workers)",
            [NOW - timedelta(seconds=59)],
        )
    with patch("autobot.panel.services.system.timezone.now", return_value=NOW):
        assert not get(authed_client, "system").json()["services"]["worker"]
    with connections["owner"].cursor() as db:
        db.execute(
            "UPDATE procrastinate_workers SET last_heartbeat=%s", [NOW - timedelta(seconds=59)]
        )
    (tmp_path / "backup.json").write_text(
        json.dumps({"finished_at": (NOW - timedelta(hours=8)).isoformat(), "ok": True})
    )
    with patch("autobot.panel.services.system.timezone.now", return_value=NOW):
        data = get(authed_client, "system").json()
    assert data["services"]["worker"] and not data["backup"]["stale"]


@pytest.mark.parametrize("failed", [False, True])
def test_tls_cached_for_hour(settings: Any, failed: bool) -> None:
    settings.PUBLIC_URL = "https://public.test/some/path"
    cache.delete("panel:tls:public.test")
    context = MagicMock()
    context.wrap_socket.return_value.__enter__.return_value.getpeercert.return_value = {
        "notAfter": "Nov 14 12:00:00 2026 GMT"
    }
    with (
        patch("autobot.panel.services.system.ssl.create_default_context", return_value=context),
        patch("autobot.panel.services.system.socket.create_connection") as connect,
        patch("autobot.panel.services.system.timezone.now", return_value=NOW),
        patch("autobot.panel.services.system.cache.set", wraps=cache.set) as store,
    ):
        if failed:
            connect.side_effect = OSError("unavailable")
        assert tls_days_left() == (None if failed else 10)
        assert tls_days_left() == (None if failed else 10)
        connect.assert_called_once_with(("public.test", 443), timeout=5)
        assert store.call_args.kwargs["timeout"] == 3600
        if not failed:
            assert context.wrap_socket.call_args.kwargs["server_hostname"] == "public.test"
    cache.delete("panel:tls:public.test")


@pytest.mark.usefixtures("clean_jobs")
def test_missing_host_state_and_unreachable_logs(
    authed_client: Any, tmp_path: Path, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from autobot.ops import system as host

    settings.OPS_STATE_DIR = tmp_path
    settings.PUBLIC_URL = ""
    settings.VICTORIALOGS_URL = "http://logs.test"
    monkeypatch.setattr(host, "PROC", tmp_path)
    monkeypatch.setattr(host, "disk", lambda: None)

    def unavailable(*args: Any, **kwargs: Any) -> Any:
        raise httpx.ConnectError("unavailable")

    monkeypatch.setattr("autobot.panel.services.system.httpx.get", unavailable)
    response = get(authed_client, "system")
    assert response.status_code == 200
    data = response.json()
    assert all(value is None for value in data["machine"].values())
    assert data["backup"] == {"stale": True}
    assert data["deploys"] == [] and data["queues"] == []
    assert not data["services"]["worker"] and not data["services"]["victorialogs"]
    assert data["tls"]["days_left"] is None
    assert data["containers"] == dict(
        available=False, generated_at=None, stale=False, maintenance=None, items=[]
    )


def test_build_containers_reports_an_available_snapshot(settings: Any, tmp_path: Path) -> None:
    settings.OPS_STATE_DIR = tmp_path
    settings.RELEASE_SHA = "abc123"
    (tmp_path / "containers.json").write_text(
        json.dumps(
            {
                "version": 1,
                "generated_at": NOW.isoformat(),
                "project": "autobot",
                "maintenance": None,
                "containers": [
                    {
                        "name": "autobot-web-1",
                        "service": "web",
                        "status": "running",
                        "health": "healthy",
                        "restart_count": 0,
                        "oom_killed": False,
                        "exit_code": 0,
                        "started_at": "2026-11-04T11:00:00Z",
                        "finished_at": None,
                        "image": "ghcr.io/owner/autobot:abc123",
                    }
                ],
            }
        )
    )
    result = system.build_containers(NOW)
    assert result.available is True and result.stale is False
    web = next(item for item in result.items if item.service == "web")
    assert web.level == "ok" and web.image_matches is True


def test_build_containers_reports_a_stale_snapshot(settings: Any, tmp_path: Path) -> None:
    settings.OPS_STATE_DIR = tmp_path
    (tmp_path / "containers.json").write_text(
        json.dumps(
            {
                "version": 1,
                "generated_at": (NOW - timedelta(minutes=10)).isoformat(),
                "project": "autobot",
                "maintenance": None,
                "containers": [],
            }
        )
    )
    result = system.build_containers(NOW)
    assert result.available is True and result.stale is True


def test_overview_uses_shared_tls_check(monkeypatch: pytest.MonkeyPatch) -> None:
    from autobot.panel.services.overview import build_overview

    monkeypatch.setattr("autobot.panel.services.overview.tls_days_left", lambda: 17)
    assert build_overview(NOW).system.tls_days_left == 17


def _tenant(monkeypatch: pytest.MonkeyPatch, **tenants: Any) -> None:
    monkeypatch.setattr(system, "get_registry", lambda: SimpleNamespace(by_slug=tenants))


def test_flow_ok_idle_and_critical(monkeypatch: pytest.MonkeyPatch) -> None:
    a = Tenant.objects.using("owner").create(
        id=uuid.uuid7(),
        slug="a",
        name="A",
        pack="toy",
        status="active",
        timezone="UTC",
        synced_at=NOW,
    )
    contact = Contact.objects.using("owner").create(tenant=a, channel="main", external_id="1")
    _tenant(monkeypatch, a=SimpleNamespace(id=a.id))

    # No traffic at all: idle.
    idle = system.flow(NOW, queues=[])
    assert idle.state == "idle"
    assert idle.received_1h == 0 and idle.answered_1h == 0

    # A message inside the last hour, answered, nothing failed: ok.
    InboundEvent.objects.using("owner").create(
        tenant=a,
        channel="main",
        kind="message",
        provider_event_id="1",
        payload={},
        status="done",
        received_at=NOW - timedelta(minutes=5),
    )
    OutboundMessage.objects.using("owner").create(
        tenant=a,
        contact=contact,
        channel="main",
        kind="reply",
        idem_key="1",
        payload={},
        status="sent",
        sent_at=NOW - timedelta(minutes=4),
    )
    ok = system.flow(NOW, queues=[])
    assert ok.state == "ok"
    assert ok.received_1h == 1 and ok.answered_1h == 1 and ok.failed_1h == 0

    # A failure in the last hour turns it critical, regardless of queue delay.
    OutboundMessage.objects.using("owner").create(
        tenant=a,
        contact=contact,
        channel="main",
        kind="reply",
        idem_key="2",
        payload={},
        status="failed",
    )
    # A discarded send is a person's decision (ADR-031), not a failure.
    OutboundMessage.objects.using("owner").create(
        tenant=a,
        contact=contact,
        channel="main",
        kind="reply",
        idem_key="discarded",
        payload={},
        status="discarded",
    )
    failed = system.flow(NOW, queues=[])
    assert failed.state == "critical"
    assert failed.failed_1h == 1
    assert failed.reason and "fallo" in failed.reason

    # A delayed inbound job is also critical, even with no failures.
    delayed = system.flow(
        NOW,
        queues=[{"queue_name": "inbound", "pending": 1, "oldest": None, "age_s": 200}],
    )
    assert delayed.state == "critical"
    assert "2 min" in (delayed.reason or "")
    # So is one on the Calendar queue: a Google outage must show.
    delayed_ext = system.flow(
        NOW,
        queues=[{"queue_name": "inbound_ext", "pending": 1, "oldest": None, "age_s": 200}],
    )
    assert delayed_ext.state == "critical"
    assert "2 min" in (delayed_ext.reason or "")


def test_bot_integration_off_unknown_and_critical(
    monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    cache.delete("health:bot:notify")
    cache.delete("bot:notify:auth")
    settings.NOTIFY_BOT_TOKEN = ""
    off = system._bot_integration("bot:notify", "Bot de avisos", "notify", off=True)
    assert off.state == "off"

    unknown = system._bot_integration("bot:notify", "Bot de avisos", "notify", off=False)
    assert unknown.state == "unknown"

    cache.set("bot:notify:auth", True, timeout=None)
    critical = system._bot_integration("bot:notify", "Bot de avisos", "notify", off=False)
    assert critical.state == "critical"
    cache.delete("bot:notify:auth")


def test_calendar_integration_counts_accessible_tenants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pack = SimpleNamespace(periodic=[SimpleNamespace(name="calendar_sweep")])
    a_id, b_id, c_id = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    _tenant(
        monkeypatch,
        a=SimpleNamespace(id=a_id, document=SimpleNamespace(status="active"), pack=pack),
        b=SimpleNamespace(id=b_id, document=SimpleNamespace(status="active"), pack=pack),
        # Offboarded tenants don't count.
        c=SimpleNamespace(id=c_id, document=SimpleNamespace(status="offboarded"), pack=pack),
    )
    cache.set(
        f"health:{a_id}",
        {"checked_at": NOW.timestamp(), "issues": []},
        timeout=None,
    )
    cache.set(
        f"health:{b_id}",
        {
            "checked_at": NOW.timestamp(),
            "issues": [SimpleNamespace(code="main:calendar_unavailable", message="x")],
        },
        timeout=None,
    )
    result = system._calendar_integration()
    assert result.state == "critical"
    assert result.detail == "1 de 2 accesibles"
    cache.delete(f"health:{a_id}")
    cache.delete(f"health:{b_id}")


def _calendar_tenants(monkeypatch: pytest.MonkeyPatch) -> tuple[uuid.UUID, uuid.UUID]:
    pack = SimpleNamespace(periodic=[SimpleNamespace(name="calendar_sweep")])
    a_id, b_id = uuid.uuid7(), uuid.uuid7()
    _tenant(
        monkeypatch,
        a=SimpleNamespace(id=a_id, document=SimpleNamespace(status="active"), pack=pack),
        b=SimpleNamespace(id=b_id, document=SimpleNamespace(status="active"), pack=pack),
    )
    return a_id, b_id


def test_calendar_integration_unchecked_tenants_are_not_critical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a_id, b_id = _calendar_tenants(monkeypatch)
    cache.set(f"health:{a_id}", {"checked_at": NOW.timestamp(), "issues": []}, timeout=None)
    cache.delete(f"health:{b_id}")
    result = system._calendar_integration()
    assert result.state == "unknown"
    assert result.detail == "1 de 2 accesibles · 1 sin comprobar"
    # A checked failure still wins over the unchecked one.
    cache.set(
        f"health:{b_id}",
        {
            "checked_at": NOW.timestamp(),
            "issues": [SimpleNamespace(code="main:calendar_unavailable", message="x")],
        },
        timeout=None,
    )
    cache.delete(f"health:{a_id}")
    assert system._calendar_integration().state == "critical"
    cache.set(f"health:{a_id}", {"checked_at": NOW.timestamp(), "issues": []}, timeout=None)
    cache.set(f"health:{b_id}", {"checked_at": NOW.timestamp(), "issues": []}, timeout=None)
    ok = system._calendar_integration()
    assert (ok.state, ok.detail) == ("ok", "2 de 2 accesibles")
    cache.delete(f"health:{a_id}")
    cache.delete(f"health:{b_id}")


def _containers(**status: str) -> Any:
    from autobot.panel.services.system import ContainerOut, ContainersOut

    items = [
        ContainerOut(
            service=service,
            name=service,
            status=state,
            health="none",
            restart_count=0,
            oom_killed=False,
            started_at=None,
            image_tag=None,
            image_matches=None,
            level="ok",
            reason=None,
        )
        for service, state in status.items()
    ]
    return ContainersOut(
        available=True, generated_at=None, stale=False, maintenance=None, items=items
    )


def test_a_stopped_worker_container_is_not_masked_by_the_heartbeat_count() -> None:
    from autobot.panel.services.system import WORKER_SERVICES, _worker_containers_running

    every = {service.replace("-", "_"): "running" for service in WORKER_SERVICES}

    def state(**override: str) -> Any:
        merged = {**every, **override}
        return _containers(**{name.replace("_", "-"): value for name, value in merged.items()})

    assert _worker_containers_running(state())
    assert not _worker_containers_running(state(worker_outbound="exited"))
    assert not _worker_containers_running(_containers(**{"worker-inbound": "running"}))
    # Without a usable snapshot the heartbeat count alone decides.
    stale = state(worker_outbound="exited").model_copy(update={"stale": True})
    assert _worker_containers_running(stale)
    unavailable = state().model_copy(update={"available": False, "items": []})
    assert _worker_containers_running(unavailable)


def test_config_state_endpoint_lists_alive_processes_and_the_ones_behind(
    authed_client: Any,
) -> None:
    from autobot.tenancy.models import ConfigFollower, ConfigRevision

    ConfigRevision.objects.using("owner").update_or_create(pk=1, defaults={"revision": 12})
    now = datetime.now(UTC)
    for pid, service, revision, age in (
        (1, "web", 12, 3),
        (2, "worker-inbound", 11, 10),
        (3, "web-panel", 1, 600),  # not alive any more
    ):
        ConfigFollower.objects.using("owner").create(
            service=service,
            host="box",
            pid=pid,
            revision=revision,
            started_at=now - timedelta(hours=2),
            seen_at=now - timedelta(seconds=age),
            last_error_at=now - timedelta(seconds=90) if pid == 2 else None,
        )
    data = get(authed_client, "system/config").json()
    assert data["revision"] == 12 and data["updated_at"]
    assert [(p["service"], p["revision"], p["behind"]) for p in data["processes"]] == [
        ("web", 12, False),
        ("worker-inbound", 11, True),
    ]
    assert set(data["processes"][0]) == {
        "service",
        "host",
        "pid",
        "revision",
        "started_at",
        "seen_at",
        "behind",
        "last_error_at",
    }
    assert data["processes"][0]["last_error_at"] is None
    assert data["processes"][1]["last_error_at"] is not None


def test_config_state_endpoint_needs_a_session(client: Any) -> None:
    assert get(client, "system/config").status_code in (401, 403)


def test_the_month_chart_keeps_detail_only_for_the_last_two_days() -> None:
    """Older samples are one point per hour holding the maximum of each reading, so a
    peak is never smoothed away; the last 48 hours keep every sample."""
    start = datetime(2026, 11, 1, tzinfo=UTC)
    hour = NOW - timedelta(days=2, hours=4)
    for minute, cpu in ((0, 10.0), (5, 95.0), (10, 20.0)):
        SystemSample.objects.using("owner").create(
            taken_at=hour.replace(minute=minute), cpu_pct=cpu, load1=cpu / 10, db_bytes=minute
        )
    SystemSample.objects.using("owner").create(taken_at=hour + timedelta(hours=1), db_bytes=7)
    for age in (1, 2):
        SystemSample.objects.using("owner").create(
            taken_at=NOW - timedelta(minutes=age), cpu_pct=age, db_bytes=1
        )
    samples = system._month_samples(start, NOW)
    assert [s["taken_at"] for s in samples[:2]] == [
        hour.replace(minute=0),
        hour + timedelta(hours=1),
    ]
    assert samples[0]["cpu_pct"] == 95.0 and samples[0]["load1"] == 9.5
    assert samples[0]["db_bytes"] == 10 and samples[1]["cpu_pct"] is None
    assert [s["cpu_pct"] for s in samples[2:]] == [2, 1]
