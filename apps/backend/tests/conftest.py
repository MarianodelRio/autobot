"""Test database setup.

fp_app cannot create databases or tables, so Django's usual test setup (create and migrate
through `default`) is replaced: the test database `test_<name>` already exists (created by
deploy/postgres/init-roles.sh with POSTGRES_TEST_DB), both aliases point to it with their
own roles, and the migrations run as fp_owner. Tests therefore query as fp_app, under RLS.
En un worktree de git la base lleva un sufijo propio y la crea `make test-db`
(`tests/helpers/bd_worktree.py`).
"""

from collections.abc import Iterator
from typing import Any

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.commands import flush
from django.db import OperationalError, connections
from django.test import TransactionTestCase
from pytest_django import DjangoDbBlocker

from tests.helpers.bd_worktree import nombre_bd_test


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Marks `db` on anything that requests `django_db`, so `-m "not db"` (make
    test-fast) never has to be kept in sync by hand. Marks `contract` on everything
    under tests/contract/, the one folder of tests against a simulated provider."""
    for item in items:
        if item.get_closest_marker("django_db") is not None:
            item.add_marker(pytest.mark.db)
        if "contract" in item.path.relative_to(item.config.rootpath).parts:
            item.add_marker(pytest.mark.contract)


@pytest.fixture(scope="session")
def django_db_setup(django_db_blocker: DjangoDbBlocker) -> Iterator[None]:
    for alias in ("default", "owner", "readonly"):
        if alias not in settings.DATABASES:
            continue
        name = settings.DATABASES[alias]["NAME"]
        test_name = nombre_bd_test(name)
        connections[alias].close()
        connections[alias].settings_dict["NAME"] = test_name
        settings.DATABASES[alias]["NAME"] = test_name
    with django_db_blocker.unblock():
        try:
            connections["owner"].ensure_connection()
        except OperationalError as exc:
            pytest.exit(
                f"No se puede abrir la base de test {settings.DATABASES['owner']['NAME']!r}: "
                f"{exc}\n¿Está levantado `db` (`make up`) y creada esa base (`make test-db`)?",
                returncode=1,
            )
        call_command("migrate", database="owner", verbosity=0, interactive=False)
        # Mirrors deploy.sh/restore.sh: a migration cannot assume every third-party app's
        # migrations (e.g. otp_totp's) already ran, so the final state is only correct
        # once apply_grants runs again after every migration has.
        call_command("apply_grants")
        # No migration seeds this row (ADR-009); otherwise it only exists once some
        # earlier transactional test's teardown creates it (`_flush_as_owner` below),
        # which made whichever test runs first in a fresh database fail with
        # `ConfigRevision.DoesNotExist` depending on run order.
        from autobot.tenancy.models import ConfigRevision

        ConfigRevision.objects.using("owner").get_or_create(pk=1)
    yield


@pytest.fixture(scope="session", autouse=True)
def _flush_as_owner() -> Iterator[None]:
    """Transactional tests empty every table with TRUNCATE after each test. fp_app may not
    TRUNCATE (it ignores RLS), so the flush always runs as fp_owner. Test-only: the roles
    keep their privileges.

    Django flushes once per alias the test declares, and `default` and `owner` are the same
    database, so the flush runs once per teardown (the second would TRUNCATE the same
    tables again). `post_migrate` is inhibited: nothing here listens to it, and it would
    only re-create permissions and content types of the apps on every test."""
    original = flush.Command.handle
    case: Any = TransactionTestCase  # _fixture_teardown is private, not in the stubs
    original_teardown = case._fixture_teardown
    state = {"flushed": False}

    def handle(self: flush.Command, *args: object, **options: object) -> None:
        if state["flushed"]:
            return
        state["flushed"] = True
        options["database"] = "owner"
        options["inhibit_post_migrate"] = True
        original(self, *args, **options)
        from autobot.tenancy.models import ConfigRevision

        ConfigRevision.objects.using("owner").get_or_create(pk=1)

    def fixture_teardown(self: Any) -> None:
        state["flushed"] = False
        original_teardown(self)

    flush.Command.handle = handle  # type: ignore[method-assign]
    case._fixture_teardown = fixture_teardown
    yield
    flush.Command.handle = original  # type: ignore[method-assign]
    case._fixture_teardown = original_teardown


@pytest.fixture(scope="session", autouse=True)
def _render_scenarios_with_both_adapters() -> Iterator[None]:
    """Every conversation scenario renders its messages with the WhatsApp and Telegram
    adapters; core's harness cannot import them itself."""
    from autobot.channels.testing import check_rendering
    from core.testing.harness import RENDER_CHECKS

    RENDER_CHECKS.append(check_rendering)
    yield
    RENDER_CHECKS.remove(check_rendering)


@pytest.fixture(scope="session", autouse=True)
def _block_external_network() -> Iterator[None]:
    """No real provider calls in CI, even when a worker starts platform periodics.

    Keep loopback/Unix sockets for PostgreSQL; MockTransport and other service doubles
    do not reach these functions. pytest.fail escapes application's except Exception,
    so an accidental external call cannot turn into a silently accepted health issue.
    """
    import ipaddress
    import socket

    def check_host(host: Any) -> None:
        if host is None or host in ("", "localhost", b"localhost"):
            return
        try:
            if ipaddress.ip_address(host.decode() if isinstance(host, bytes) else host).is_loopback:
                return
        except ValueError:
            pass
        pytest.fail("External network disabled in tests", pytrace=False)

    original_resolve = socket.getaddrinfo
    original_lookup = socket.gethostbyname
    original_lookup_ex = socket.gethostbyname_ex
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def resolve(host: Any, *args: Any, **kwargs: Any) -> Any:
        check_host(host)
        return original_resolve(host, *args, **kwargs)

    def lookup(host: str) -> str:
        check_host(host)
        return original_lookup(host)

    def lookup_ex(host: str) -> tuple[str, list[str], list[str]]:
        check_host(host)
        return original_lookup_ex(host)

    def connect(sock: socket.socket, address: Any) -> None:
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check_host(address[0])
        original_connect(sock, address)

    def connect_ex(sock: socket.socket, address: Any) -> int:
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check_host(address[0])
        return original_connect_ex(sock, address)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket, "getaddrinfo", resolve)
        patch.setattr(socket, "gethostbyname", lookup)
        patch.setattr(socket, "gethostbyname_ex", lookup_ex)
        patch.setattr(socket.socket, "connect", connect)
        patch.setattr(socket.socket, "connect_ex", connect_ex)
        yield


@pytest.fixture(autouse=True)
def reset_channel_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """The in-memory limits of the demo and owner bots start empty in every test."""
    from autobot.channels import views
    from autobot.channels.demo import invites, selector
    from autobot.channels.ratelimit import WindowLimiter
    from autobot.owner import inbox
    from autobot.runtime import notifications
    from autobot.runtime.ratelimit import SlotLimiter

    monkeypatch.setattr(views, "limiter", WindowLimiter())
    # The notify bot's limiter is real in test_notice_rate_limit.py; elsewhere it never waits.
    monkeypatch.setattr(
        notifications, "LIMITER", SlotLimiter(rate_per_s=1_000_000, key_interval_s=0)
    )
    monkeypatch.setattr(selector, "refusals", WindowLimiter(limit=3, window_s=3600))
    monkeypatch.setattr(
        selector, "event_limiter", WindowLimiter(limit=selector.EVENTS_PER_MINUTE, window_s=60)
    )
    monkeypatch.setattr(
        invites, "failed_redeems", WindowLimiter(limit=invites.MAX_FAILED_REDEEMS, window_s=3600)
    )
    monkeypatch.setattr(
        selector,
        "stranger_limiter",
        WindowLimiter(limit=selector.STRANGER_EVENTS_PER_MINUTE, window_s=60),
    )
    monkeypatch.setattr(inbox, "NOT_LINKED_LIMIT", WindowLimiter(limit=3, window_s=3600))
    monkeypatch.setattr(
        inbox, "chat_limiter", WindowLimiter(limit=inbox.CHAT_EVENTS_PER_MINUTE, window_s=60)
    )
    monkeypatch.setattr(
        inbox,
        "stranger_limiter",
        WindowLimiter(limit=inbox.STRANGER_EVENTS_PER_MINUTE, window_s=60),
    )


@pytest.fixture
def tenants(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Seed versioned config and encrypted secrets, resetting the runtime limits."""
    from autobot.channels import views
    from autobot.channels.ratelimit import WindowLimiter
    from autobot.runtime import process
    from autobot.tenancy.registry import reset_registry
    from tests.platform.tenancy.helpers import PACKS, TG_SECRETS, WA_SECRETS, seed_db

    monkeypatch.setattr("packs.registry.PACKS", PACKS)
    monkeypatch.setattr(views, "limiter", WindowLimiter())
    monkeypatch.setattr(process, "contact_limiter", WindowLimiter(limit=20, window_s=60))

    def setup(*docs: dict[str, Any], secrets: dict[str, Any] | None = None) -> None:
        default = {
            d["slug"]: WA_SECRETS if d["channel"]["type"] == "whatsapp" else TG_SECRETS
            for d in docs
            if "channel" in d  # a demo tenant has none
        }
        seed_db(*docs, secrets=default if secrets is None else secrets)

    yield setup
    reset_registry()


@pytest.fixture
def clean_jobs(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The flush does not reach Procrastinate's tables (unmanaged models): emptied before
    the test (a test without this fixture may have left jobs behind) and after it."""
    from autobot.runtime.jobs import app

    def clear() -> None:
        with connections["owner"].cursor() as cursor:
            # Periodic defers reference their job: they go first.
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")

    # Worker tests may cross a five-minute boundary and automatically enqueue this
    # new platform periodic. Its service checks have their own mocked integration
    # tests; unrelated runtime workers must never query external health endpoints.
    monkeypatch.setattr(app.tasks["ops_check"], "func", lambda timestamp: None)
    clear()
    yield
    clear()


from tests.packs.salon.salon_helpers import salon_setup  # noqa: F401, E402


@pytest.fixture(autouse=True)
def _whatsapp_fixtures_never_age(monkeypatch: pytest.MonkeyPatch) -> None:
    """The WhatsApp fixtures carry fixed timestamps; the real 48 h freshness limit would
    drop them as time passes. The tests of the limit itself set `MAX_AGE` explicitly."""
    from datetime import timedelta

    from autobot.channels.whatsapp import adapter

    monkeypatch.setattr(adapter, "MAX_AGE", timedelta(days=365 * 100))


@pytest.fixture(autouse=True)
def reset_calendar_breaker() -> Iterator[None]:
    """The Calendar circuit breaker is process-wide: a test that makes Google fail must
    not leave it open for the next one."""
    from integrations.google_calendar import BREAKER

    BREAKER.reset()
    yield
    BREAKER.reset()


@pytest.fixture(autouse=True)
def reset_provider_breaker() -> Iterator[None]:
    """The outbound provider breaker is process-wide: a test that makes Meta fail must not
    leave it open for the next one."""
    from autobot.runtime.outbound import BREAKER

    BREAKER.reset()
    yield
    BREAKER.reset()
