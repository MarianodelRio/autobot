"""Closing a job when the database fails right then.

When a job ends, the Procrastinate worker stores its final state (`finish_job`, or
`retry_job` if it reschedules it) and does not retry it: if that one query fails
(`lock_timeout`, a lost connection), the error goes to nobody ("Task exception was never
retrieved"), the job stays `doing` with its worker alive and beating, `retry_stalled_jobs`
does not see it (it looks for dead workers) and no job under the same `lock` runs again.

`install` wraps those two methods of the worker's job manager so they retry on database
errors, for about `CLOSE_BUDGET_S` in all. Only the worker's calls are wrapped:
`retry_stalled_jobs` and the panel go through `*_by_id_async`/`*_by_id`, which stay as they
are.

The ambiguous case: the first command took effect and only its answer was lost. Before
each new try the job is read again; if it is no longer the run the worker had (another
status, or its `attempts` moved) the command was already applied and there is nothing left
to do. Repeating `retry_job` blindly would queue again a job that may already be running.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import psycopg
from procrastinate.jobs import Job, Status
from procrastinate.manager import JobManager

log = logging.getLogger(__name__)

# Waits between tries (the first one is immediate), growing; the budget caps the whole
# closing, tries included, so a worker never holds a slot much longer than a blip lasts.
CLOSE_WAITS_S: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0, 8.0, 12.0)
CLOSE_BUDGET_S = 30.0

_DB_ERRORS = (psycopg.OperationalError, psycopg.InterfaceError)  # PoolTimeout is one


def is_database_failure(error: BaseException) -> bool:
    """A connection or concurrency failure (Procrastinate wraps it in `ConnectorException`,
    with the psycopg error as its cause): worth trying again."""
    seen: BaseException | None = error
    for _ in range(5):
        if seen is None:
            return False
        if isinstance(seen, _DB_ERRORS):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


async def _still_running(manager: JobManager, job: Job) -> bool:
    """The job is still the `doing` run the worker has (a closing command did not take
    effect). Not found, another status or another `attempts` mean it was already closed."""
    found = list(await manager.list_jobs_async(id=job.id))
    if not found:
        return False
    current = found[0]
    status = getattr(current.status, "value", current.status)
    return status == Status.DOING.value and current.attempts == job.attempts


async def close_with_retries(
    manager: JobManager, job: Job, command: Callable[[], Awaitable[None]]
) -> None:
    last: BaseException | None = None
    try:
        async with asyncio.timeout(CLOSE_BUDGET_S):
            for tries, wait in enumerate((*CLOSE_WAITS_S, None)):
                try:
                    if tries and not await _still_running(manager, job):
                        log.info("job %s was already closed: nothing left to do", job.id)
                        return
                    await command()
                    if tries:
                        log.warning("job %s closed after %s tries", job.id, tries + 1)
                    return
                except Exception as e:
                    if wait is None or not is_database_failure(e):
                        raise
                    last = e
                    log.warning(
                        "closing job %s failed (%s): retrying in %s s",
                        job.id,
                        type(e).__name__,
                        wait,
                    )
                await asyncio.sleep(wait)
    except TimeoutError:
        if last is None:
            raise
        raise last from None


def install(manager: JobManager) -> None:
    """Wrap `finish_job` and `retry_job` of the worker's manager (once)."""
    if getattr(manager, "_closes_with_retries", False):
        return
    finish_job = manager.finish_job
    retry_job = manager.retry_job

    async def finish(job: Job, *args: Any, **kwargs: Any) -> None:
        await close_with_retries(manager, job, lambda: finish_job(job, *args, **kwargs))

    async def retry(job: Job, *args: Any, **kwargs: Any) -> None:
        await close_with_retries(manager, job, lambda: retry_job(job, *args, **kwargs))

    manager.finish_job = finish  # type: ignore[method-assign]
    manager.retry_job = retry  # type: ignore[method-assign]
    manager._closes_with_retries = True  # type: ignore[attr-defined]
