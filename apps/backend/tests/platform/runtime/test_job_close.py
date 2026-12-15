"""The worker closes a job (`finish_job`, or `retry_job` when it reschedules it) and, if the
database fails right then, tries again: otherwise the job stays `doing` with its worker
alive, which `retry_stalled_jobs` does not see, and everything under its `lock` stops."""

import logging
from typing import Any

import psycopg
import pytest
from django.db import connections
from procrastinate import RetryStrategy, sql
from procrastinate.contrib.django.django_connector import DjangoConnector
from procrastinate.exceptions import ConnectorException
from procrastinate.psycopg_connector import PsycopgConnector

from autobot.runtime.jobs import INBOUND, QUEUES, app
from core.errors import TransientError

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]

RAN: list[str] = []


@app.task(queue=INBOUND, name="tests.close_ok")
def close_ok(label: str) -> None:
    RAN.append(label)


@app.task(
    queue=INBOUND,
    name="tests.close_flaky",
    retry=RetryStrategy(max_attempts=1, wait=0, retry_exceptions={TransientError}),
)
def close_flaky(label: str) -> None:
    RAN.append(label)
    raise TransientError("later")


@pytest.fixture(autouse=True)
def clear_ran() -> None:
    RAN.clear()


@pytest.fixture(autouse=True)
def fast_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        from autobot.runtime import job_close
    except ImportError:  # before the fix exists
        return
    monkeypatch.setattr(job_close, "CLOSE_WAITS_S", (0.01, 0.01, 0.01, 0.01))
    monkeypatch.setattr(job_close, "CLOSE_BUDGET_S", 5.0)


class Failing:
    """Makes the worker connector fail on the next `times` runs of a query on one job: `applied`
    runs it first (the command took effect and only the answer was lost)."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, query: str, job_id: int, times: int, applied: bool
    ):
        self.job, self.query, self.times, self.applied = job_id, query, times, applied
        self.calls = 0
        original = PsycopgConnector.execute_query_async

        async def execute(connector: Any, query: Any, **arguments: Any) -> None:
            if query == self.query and arguments["job_id"] == self.job:
                self.calls += 1
                if self.times > 0:
                    self.times -= 1
                    if self.applied:
                        await original(connector, query, **arguments)
                    raise ConnectorException from psycopg.OperationalError("connection lost")
            await original(connector, query, **arguments)

        monkeypatch.setattr(PsycopgConnector, "execute_query_async", execute)


def run_worker() -> None:
    assert isinstance(app.connector, DjangoConnector)
    for _ in range(10):
        with app.replace_connector(app.connector.get_worker_connector()) as worker_app:
            worker_app.run_worker(
                queues=list(QUEUES),
                concurrency=2,
                wait=False,
                install_signal_handlers=False,
                listen_notify=False,
            )
        if "todo" not in rows("tests.close_ok") + rows("tests.close_flaky"):
            return


def rows(task: str, column: str = "status") -> list[Any]:
    with connections["owner"].cursor() as cursor:
        cursor.execute(
            f"SELECT {column} FROM procrastinate_jobs WHERE task_name = %s ORDER BY id", [task]
        )
        return [r[0] for r in cursor.fetchall()]


def test_a_failed_finish_is_retried_and_the_job_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    job_id = close_ok.defer(label="a")
    failing = Failing(monkeypatch, sql.queries["finish_job"], job_id, times=2, applied=False)
    run_worker()
    assert rows("tests.close_ok") == ["succeeded"]
    assert failing.calls == 3 and RAN == ["a"]


def test_a_finish_that_took_effect_but_lost_its_answer_is_not_an_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The retry finds the job no longer `doing`: that is the first command applied, not an
    error, and nothing is reopened."""
    with caplog.at_level(logging.WARNING):
        job_id = close_ok.defer(label="a")
        failing = Failing(monkeypatch, sql.queries["finish_job"], job_id, times=1, applied=True)
        run_worker()
    assert rows("tests.close_ok") == ["succeeded"]
    assert failing.calls == 1 and RAN == ["a"]
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_a_failed_retry_job_is_retried_and_the_job_goes_back_to_todo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job_id = close_flaky.defer(label="b")
    failing = Failing(monkeypatch, sql.queries["retry_job"], job_id, times=2, applied=False)
    run_worker()
    # Run, rescheduled (after the failed closes), run again, failed for good.
    assert RAN == ["b", "b"]
    assert rows("tests.close_flaky") == ["failed"]
    assert rows("tests.close_flaky", "attempts") == [2]
    assert failing.calls == 3


def test_a_retry_job_that_took_effect_is_not_applied_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the first `retry_job` took effect, the job is `todo` (or already running again):
    the second one must not queue it a second time."""
    job_id = close_flaky.defer(label="b")
    Failing(monkeypatch, sql.queries["retry_job"], job_id, times=1, applied=True)
    run_worker()
    assert RAN == ["b", "b"]
    assert rows("tests.close_flaky", "attempts") == [2]


def test_when_the_database_does_not_come_back_the_error_is_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job_id = close_ok.defer(label="a")
    failing = Failing(monkeypatch, sql.queries["finish_job"], job_id, times=99, applied=False)
    run_worker_once()
    assert rows("tests.close_ok") == ["doing"]
    assert failing.calls == 5  # the first try and four retries


def run_worker_once() -> None:
    assert isinstance(app.connector, DjangoConnector)
    with app.replace_connector(app.connector.get_worker_connector()) as worker_app:
        worker_app.run_worker(
            queues=list(QUEUES),
            concurrency=2,
            wait=False,
            install_signal_handlers=False,
            listen_notify=False,
        )
