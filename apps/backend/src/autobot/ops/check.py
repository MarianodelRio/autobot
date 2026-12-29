"""Five-minute worker checks; external calls happen after tenant transactions."""

import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from statistics import median
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError, connection, transaction
from django.db.models import Max, Q
from django.utils import timezone

from autobot.channels.demo.doors import door
from autobot.channels.telegram.polling import DEMO_WEBHOOK_PATH, NOTIFY_WEBHOOK_PATH
from autobot.channels.telegram.registration import expected_webhook_url
from autobot.ops import cases, containers, health, incidents, queues, state, system
from autobot.ops.models import OpsAlert, SystemSample
from autobot.runtime.cache import auth_flag_key
from autobot.runtime.models import (
    DEMO_CHANNELS,
    Channel,
    InboundEvent,
    Notification,
    OutboundMessage,
    OwnerLink,
)
from autobot.runtime.notifications import (
    UNDELIVERED,
    bot_secrets,
    resolve_alert,
    retry_undelivered,
    send_ops_alert,
)
from autobot.runtime.periodic import channels_for
from autobot.runtime.sweeps import LiveJobs, all_live_jobs, sweep_in_tx
from autobot.tenancy import followers
from autobot.tenancy.registry import LoadedTenant, get_registry
from autobot.tenancy.tx import tenant_tx
from core.proactive import TemplateSpec

SAMPLE_RETENTION = timedelta(days=62)
DISK_WARNING_PCT = 80
DISK_CRITICAL_PCT = 95
# Inodes: ext4 fixes their number at format time; running out gives ENOSPC with free bytes.
INODES_WARNING_PCT = 80
INODES_CRITICAL_PCT = 95
# Sustained pressure: the reading of this run and the previous sample (taken by the run
# before, so at most SAMPLE_MAX_AGE old) must both be above the threshold.
MEMORY_HIGH_PCT = 90
LOAD_PER_CPU = 2.0
SWAP_HIGH_PCT = 50
SAMPLE_MAX_AGE = timedelta(minutes=15)
# backup.sh runs hourly and writes backup.json on exit, successful or not.
BACKUP_STALE = timedelta(hours=3)
# An open critical alert whose Telegram delivery failed this long means the alert channel
# is broken: the success heartbeat is withheld so healthchecks.io warns from outside.
ALERT_CHANNEL_GRACE = timedelta(minutes=15)
# The operator prunes the backup repository by hand (ADR-021); ops_check alerts when the
# last prune (a marker snapshot, read by backup.sh into backup-prune.json) is older.
PRUNE_OVERDUE = timedelta(days=10)
# Paused (2026-11-26): the operator does not prune on a schedule for now, so an overdue
# prune is neither an alert nor a warning in the daily summary. Set to True to restore it.
PRUNE_ALERT_ENABLED = False

CHECK_FAILED = "check_failed"

# `config_stale`: a live process still on an older configuration revision this long after
# the revision changed (ADR-030): the refresher normally catches up in about 2 s.
CONFIG_STALE_AFTER = timedelta(seconds=60)

# `tenant_silent`: no customer message for max(SILENT_MIN, SILENT_GAP_FACTOR x the median
# gap between its messages over the last SILENT_WINDOW). 90 h so a business closed for the
# weekend (even a long one, Friday evening to Tuesday morning) does not alert when it
# reopens; business hours are not modelled.
SILENT_MIN = timedelta(hours=90)
SILENT_WINDOW = timedelta(days=14)
SILENT_GAP_FACTOR = 3
SILENT_MIN_HISTORY = 5  # messages seen; a new tenant (or a tester's one) never alerts

# Health issue codes of a tenant that are alerts of their own, not `health:<code>`.
HEALTH_KINDS = {
    "webhook_unsubscribed": "webhook_unsubscribed",
    "number_quality": "number_quality",
    "telegram_webhook_unregistered": "webhook_unsubscribed",
    "telegram_webhook": "webhook_errors",
    "telegram_webhook_backlog": "webhook_errors",
}

# Seconds of external health checks (Meta, Telegram, Google — including read/write/timezone
# probes on Calendar, one per channel on demos) one run may spend; the tenants still due are
# checked on the next runs, the most overdue first.
HEALTH_BUDGET_S = 90.0

# A provider-wide outage (Meta, Telegram or Google) is one alert, not one per tenant. The
# per-tenant alerts it causes are held back while it lasts and for OUTAGE_GRACE after, the
# time the tenants' cached health results (RETRY_FAILED_S) take to be refreshed. Google
# has no breaker signal shared between processes: it is an outage when at least
# GOOGLE_OUTAGE_MIN calendar tenants, and GOOGLE_OUTAGE_RATIO of them, report Calendar
# trouble in the same run. A few tenants (one broken calendar share) alert on their own.
OUTAGE_GRACE = timedelta(minutes=20)
GOOGLE_OUTAGE_MIN = 5
GOOGLE_OUTAGE_RATIO = 0.3
CALENDAR_OUTAGE = "calendar_outage"
PROVIDER_HEALTH_KINDS = {
    "whatsapp": "health:whatsapp_unavailable",
    "telegram": "health:telegram_unavailable",
}

DEMO_LABELS = {Channel.DEMO_TG: "Telegram", Channel.DEMO_WA: "WhatsApp"}
MADRID = ZoneInfo("Europe/Madrid")

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Shared:
    """What every tenant's check needs and is read once per run, not once per tenant."""

    live: LiveJobs  # the live jobs of the sweeps (`all_live_jobs`)
    linked: set[UUID]  # tenants whose owner has connected a notice chat
    signals: dict[str, Any]  # runtime signals of every channel (`state.read_many`)
    snapshots: dict[UUID | str, health.HealthSnapshot | None]  # cached health results


def silent_threshold(received: list[datetime]) -> timedelta:
    """`received`: message times, newest first, within the window."""
    gaps = [(a - b).total_seconds() for a, b in zip(received, received[1:], strict=False)]
    if not gaps:
        return SILENT_MIN
    return max(SILENT_MIN, SILENT_GAP_FACTOR * timedelta(seconds=median(gaps)))


def _is_silent(now: datetime) -> bool:
    """Inside a tenant transaction: an indexed read of the main channel's messages."""
    messages = InboundEvent.objects.filter(channel=Channel.MAIN, kind=InboundEvent.Kind.MESSAGE)
    # Every five minutes for every tenant: the common case (a message within SILENT_MIN,
    # the threshold's floor) costs one indexed row, never the whole window.
    last_seen = messages.order_by("-received_at").values_list("received_at", flat=True).first()
    if last_seen is None or now - last_seen <= SILENT_MIN:
        return False
    recent = list(
        messages.filter(received_at__gte=now - SILENT_WINDOW)
        .order_by("-received_at")
        .values_list("received_at", flat=True)[:2000]
    )
    if recent:
        last = recent[0]
        history = len(recent)
    else:
        older = list(messages.order_by("-received_at").values_list("received_at", flat=True)[:5])
        if not older:
            return False
        last, history = older[0], len(older)
    if history < SILENT_MIN_HISTORY:
        return False
    return now - last > silent_threshold(recent)


@dataclass(frozen=True)
class Finding:
    kind: str
    tenant_id: UUID | None
    text: str
    # Explained by a platform-wide outage that has its own alert (see `_suppress_outages`):
    # not raised, and an open alert of the same key is resolved without a message.
    suppressed: bool = False
    # The incident's cases as computed now (ADR-031): how many and the newest one. None
    # for a kind without cases.
    case_count: int | None = None
    last_case_at: datetime | None = None
    details: dict[str, Any] | None = None


# Event kinds whose cases come from a table, after the review watermark (ADR-031).
TABLE_EVENTS = Q(kind__startswith="outbound_rejected:") | Q(kind="notification_failed")


def _event_marks() -> dict[incidents.Key, datetime]:
    return incidents.watermarks(TABLE_EVENTS | Q(kind__startswith="failed_job:"))


def _month(now: datetime, tenant: LoadedTenant | None = None) -> tuple[datetime, str]:
    """The start of the calendar month (the tenant's zone, else Madrid's) and its label."""
    zone = tenant.info.timezone if tenant is not None else MADRID
    local = now.astimezone(zone)
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start, start.strftime("%Y-%m")


def _billing_reviewed(kind: str, tenant_id: UUID | None, month: str) -> bool:
    """`billing` is an event once per calendar month: reviewed this month, it stays quiet
    until the next one."""
    return OpsAlert.objects.filter(
        kind=kind, tenant_id=tenant_id, resolved_at__isnull=False, details__month=month
    ).exists()


def _check_rows(
    tenant: LoadedTenant,
    now: datetime,
    out: list[Finding],
    pending: list[tuple[str, str]],
    marks: dict[incidents.Key, datetime],
    shared: Shared,
) -> tuple[list[str], int]:
    """The tenant-transaction part of `_check_tenant` (its rows): findings appended to `out`
    and `pending`; returns the channels with a recent auth rejection and the demo WhatsApp
    billables."""
    demo_wa_billable = 0
    if (
        tenant.document.status == "active"
        and not tenant.is_demo
        and tenant.main_enabled
        and _is_silent(now)
    ):
        pending.append(
            (
                "tenant_silent",
                "🟠 Sin mensajes de clientes desde hace más de lo habitual: revisa que"
                " el canal sigue conectado.",
            )
        )
    messages = OutboundMessage.objects.all()
    # Messages already unknown before this version have no transition time.
    # First observation establishes a conservative lower bound, never creation.
    messages.filter(status="unknown", unknown_at__isnull=True).update(unknown_at=now)
    day_ago = now - timedelta(hours=24)
    slug = tenant.slug
    ambiguous = cases.tally(cases.ambiguous(messages, now))
    if ambiguous.count:
        out.append(
            Finding(
                "outbound_ambiguous",
                tenant.id,
                f"{slug}: 🟠 {ambiguous.count} envíos sin confirmar que la conciliación"
                " automática no resolvió.",
                case_count=ambiguous.count,
                last_case_at=ambiguous.last,
            )
        )
    # Rejected sends, one event per error class, counted after its watermark.
    floor = min(
        [now - incidents.BOOTSTRAP]
        + [
            at
            for (kind, tid), at in marks.items()
            if tid == tenant.id and kind.startswith("outbound_rejected:")
        ]
    )
    for cls, pairs in cases.rejected_pairs(messages, tenant, floor).items():
        after = incidents.bound(marks, f"outbound_rejected:{cls}", tenant.id, now)
        rejected = cases.tally(cases.rejected(messages, pairs, after))
        if rejected.count:
            emoji = "🟡" if cls in incidents.REJECTED_NOTICE else "🟠"
            title = incidents.kind_info(f"outbound_rejected:{cls}").title.lower()
            out.append(
                Finding(
                    f"outbound_rejected:{cls}",
                    tenant.id,
                    f"{slug}: {emoji} {title} ({rejected.count}).",
                    case_count=rejected.count,
                    last_case_at=rejected.last,
                    details={"error_class": cls},
                )
            )
    notices = Notification.objects.all()
    # A notice is claimed `failed` before the provider is called and an ambiguous
    # result stays so (never resent blindly). With the owner chat and the bot
    # configured, a failed one was a rejected or ambiguous delivery. An `expired` one
    # (still undelivered after NOTICE_TTL, i.e. the bot was unreachable for hours; a
    # rate-limit backlog drains in seconds) is a lost notice too.
    if bot_secrets() is not None and tenant.id in shared.linked:
        after = incidents.bound(marks, "notification_failed", tenant.id, now)
        lost = cases.tally(cases.lost_notices(notices, after))
        if lost.count:
            out.append(
                Finding(
                    "notification_failed",
                    tenant.id,
                    f"{slug}: 🟠 {lost.count} avisos al dueño fallidos, ambiguos o caducados.",
                    case_count=lost.count,
                    last_case_at=lost.last,
                )
            )
    # Notices held because the owner never linked a chat are not failures (they go out
    # when they link), but a real business whose owner hears nothing needs a nudge.
    # A demo's owner is the person trying it: not checked.
    if not tenant.is_demo and tenant.document.status == "active" and tenant.id not in shared.linked:
        held = cases.tally(cases.held_notices(notices, now))
        if held.count:
            out.append(
                Finding(
                    "owner_unlinked",
                    tenant.id,
                    f"{slug}: 🟡 {held.count} avisos retenidos: el dueño no ha conectado"
                    " su chat de avisos.",
                    case_count=held.count,
                    last_case_at=held.last,
                )
            )
    # A demo-door rejection belongs to the platform's own credentials, not the
    # tenant's configured main-channel credentials.
    # Only a recent rejection counts, and only while no send of that channel has gone
    # through since: a later success proves the credential works again.
    auth_channels = [
        row["channel"]
        for row in messages.filter(last_error__startswith="auth:", created_at__gte=day_ago)
        .values("channel")
        .order_by()
        .annotate(last=Max("created_at"))
        if not messages.filter(
            channel=row["channel"], status="sent", sent_at__gt=row["last"]
        ).exists()
    ]
    channel = tenant.document.channel
    start, month = _month(now, tenant)
    if channel is not None and channel.type == "whatsapp":
        count = messages.filter(channel=Channel.MAIN, billable=True, sent_at__gte=start).count()
        if count > channel.monthly_alert_threshold and not _billing_reviewed(
            "billing", tenant.id, month
        ):
            out.append(
                Finding(
                    "billing",
                    tenant.id,
                    f"{slug}: 🟡 {count} mensajes facturables de WhatsApp este mes, por"
                    f" encima del umbral ({channel.monthly_alert_threshold}).",
                    case_count=1,
                    details={"month": month},
                )
            )
    if tenant.is_demo:
        demo_wa_billable += messages.filter(
            channel=Channel.DEMO_WA, billable=True, sent_at__gte=start
        ).count()
    return auth_channels, demo_wa_billable


def _check_tenant(
    tenant: LoadedTenant,
    now: datetime,
    out: list[Finding],
    marks: dict[incidents.Key, datetime],
    shared: Shared,
    budget: health.HealthBudget | None = None,
) -> int:
    """The findings of one tenant, appended to `out`; returns its demo WhatsApp billables.
    `marks`: the review watermarks of the table events (`_event_marks`) and `shared`, both
    read once per run."""
    demo_wa_billable = 0
    if tenant.document.status == "offboarded":
        return 0
    pending: list[tuple[str, str]] = []
    if tenant.is_degraded or (not tenant.is_demo and not tenant.main_enabled):
        pending.append(
            ("tenant_unavailable", "🔴 Tenant degradado o canal sin secretos/configuración.")
        )
    failure: Exception | None = None
    auth_channels: list[str] = []
    with tenant_tx(tenant.id):
        # One transaction for the whole tenant; each part in its own savepoint, so a failing
        # one is undone alone and never takes the other with it.
        sweep = sweep_in_tx(tenant, now, shared.live)
        # A send cut while `sending` becomes `unknown` (`outbound_ambiguous` covers it); this
        # is only the pending ones too old to queue again.
        if sweep.outbound_stuck:
            pending.append(
                (
                    "outbound_stuck",
                    "🟠 Envíos pendientes sin trabajo y demasiado antiguos para reencolarlos.",
                )
            )
        if sweep.inbound_stuck:
            pending.append(
                (
                    "inbound_stuck",
                    "🔴 Eventos entrantes pendientes sin trabajo desde hace más de 5 minutos"
                    f" ({sweep.inbound_requeued} reencolados).",
                )
            )
        try:
            with transaction.atomic():
                auth_channels, billable = _check_rows(tenant, now, out, pending, marks, shared)
            demo_wa_billable += billable
        except Exception as e:
            failure = e
    if failure is not None:
        raise failure
    for auth_channel in auth_channels:
        if auth_channel in DEMO_CHANNELS:
            # The platform's demo door: no tenant, so no slug.
            label = DEMO_LABELS.get(Channel(auth_channel), auth_channel)
            out.append(
                Finding(
                    f"auth:{auth_channel}",
                    None,
                    f"🔴 Bot de demo ({label}): envío rechazado por autenticación.",
                )
            )
        else:
            pending.append(("auth", "🔴 Envío del canal principal rechazado por autenticación."))
    for bound_channel in channels_for(tenant):
        signal = shared.signals.get(state.key(tenant.id, bound_channel))
        signal = signal if isinstance(signal, dict) else {}
        if signal.get("calendar_unavailable") or signal.get("calendar_errors", 0) >= 3:
            pending.append(
                (
                    f"calendar:{bound_channel}",
                    "🔴 Calendar sin acceso o con tres errores seguidos.",
                )
            )
        if signal.get("errors", 0) >= 3:
            pending.append(
                (f"errors:{bound_channel}", "🔴 El tenant acumula tres errores seguidos.")
            )
        if tenant.pack and any(p.name == "calendar_sweep" for p in tenant.pack.periodic):
            baseline = state.sweep_baseline(tenant.id, bound_channel, now, shared.signals)
            if now - baseline > timedelta(hours=1):
                pending.append(
                    (
                        f"sweep:{bound_channel}",
                        "🟠 Barrido sin completarse desde hace más de una hora.",
                    )
                )
    issues = health.daily_tenant_health(tenant, budget=budget, snapshots=shared.snapshots)
    for issue in issues:
        kind = HEALTH_KINDS.get(issue.code, f"health:{issue.code}")
        pending.append((kind, f"{issue.severity} {issue.message}"))
    for kind, text in pending:
        out.append(Finding(kind, tenant.id, f"{tenant.slug}: {text}"))
    return demo_wa_billable


def _demo_wa_required_templates(tenants: Iterable[LoadedTenant]) -> list[TemplateSpec]:
    """Every WhatsApp template an active, non-degraded demo tenant's pack currently
    needs (AC-06), deduplicated by (name, language)."""
    return list(
        {
            (template.name, template.language): template
            for tenant in tenants
            if tenant.document.status == "active"
            and not tenant.is_degraded
            and tenant.pack is not None
            for template in tenant.pack.templates_for(tenant.config)
        }.values()
    )


def _queue_lag_findings(lags: list[queues.QueueLag], now: datetime) -> list[Finding]:
    out: list[Finding] = []
    for lag in lags:
        waiting = lag.ready_age_s(now)
        running = lag.running_age_s(now)
        limit = queues.LAG_THRESHOLD_S.get(lag.queue_name)
        stuck = queues.STUCK_S.get(lag.queue_name, queues.DEFAULT_STUCK_S)
        reasons = []
        if limit is not None and waiting is not None and waiting > limit:
            reasons.append(f"trabajo listo esperando {waiting / 60:.0f} min (límite {limit // 60})")
        if running is not None and running > stuck:
            reasons.append(f"trabajo en curso desde hace {running / 60:.0f} min")
        if reasons:
            out.append(
                Finding(
                    f"queue_lag:{lag.queue_name}",
                    None,
                    f"🟠 Cola {lag.queue_name} atrasada: {'; '.join(reasons)}.",
                )
            )
    return out


BEHIND_SEEN_TIMEOUT = 7 * 24 * 3600


def _behind_for(follower: followers.Follower, now: datetime) -> timedelta:
    """How long this process has been on this revision while the database's is another:
    measured from the first check that saw it so, kept in the cache by host, pid and
    revision (it outlives the worker that runs this check, and a later change of the
    database's revision does not restart it)."""
    key = f"config:behind:{follower.host}:{follower.pid}:{follower.revision}"
    since: datetime | None = cache.get(key)
    if since is None:
        cache.set(key, now, timeout=BEHIND_SEEN_TIMEOUT)
        return timedelta(0)
    return now - since


def _config_findings(now: datetime) -> list[Finding]:
    """A live process that keeps a configuration other than the database's for more than
    CONFIG_STALE_AFTER since THIS process was first seen so, or whose checks have been
    failing for that long. A process that is not alive (it stopped writing) is not in
    this list: the container checks and the service alerts cover it."""
    try:
        config = followers.read_state(now)
    except DatabaseError:
        log.exception("configuration followers query failed")
        return []
    behind = [f for f in config.followers if f.behind and _behind_for(f, now) > CONFIG_STALE_AFTER]
    failing = [
        f
        for f in config.followers
        if f.last_error_at is not None and now - f.last_error_at > CONFIG_STALE_AFTER
    ]
    if not behind and not failing:
        return []
    names = ", ".join(sorted({f.service for f in [*behind, *failing]}))
    reasons = []
    if behind:
        reasons.append(
            f"siguen en una revisión distinta de la {config.revision} desde hace más de 1 minuto"
        )
    if failing:
        reasons.append("fallan al comprobar o recargar la configuración desde hace más de 1 minuto")
    return [
        Finding(
            "config_stale",
            None,
            f"🟠 Procesos con la configuración desactualizada ({names}): "
            + "; ".join(reasons)
            + ".",
        )
    ]


def _google_signal(kind: str) -> bool:
    """A per-tenant finding that says Google Calendar is failing for it."""
    return kind.startswith("calendar:") or (
        kind.startswith("health:") and kind.endswith(":calendar_unavailable")
    )


@dataclass(frozen=True)
class OutageScope:
    """Which per-tenant alert kinds a provider-wide outage explains right now."""

    provider_kinds: frozenset[str]
    google: bool  # Calendar failing for many tenants, or just recovered
    google_down: bool
    affected: int
    calendar_tenants: int
    # Tenants whose pack calls Calendar: a Google outage does not explain the errors of
    # the others (e.g. bus), which keep their own alert.
    calendar_ids: frozenset[UUID] = frozenset()

    def explains(self, kind: str, tenant_id: UUID | None = None) -> bool:
        return kind in self.provider_kinds or (
            self.google
            and (
                _google_signal(kind)
                or (kind.startswith("errors:") and tenant_id in self.calendar_ids)
            )
        )


def outage_scope(
    findings: list[Finding], tenants: list[LoadedTenant], now: datetime
) -> OutageScope:
    provider_kinds = frozenset(
        PROVIDER_HEALTH_KINDS[p]
        for p in {*state.providers_down(now), *state.providers_recovering(now, OUTAGE_GRACE)}
    )
    calendar_ids = frozenset(
        t.id
        for t in tenants
        if t.pack is not None
        and t.pack.needs_calendar
        and not t.is_degraded
        and t.document.status != "offboarded"
    )
    calendar_tenants = len(calendar_ids)
    affected = len({f.tenant_id for f in findings if f.tenant_id and _google_signal(f.kind)})
    google_down = affected >= GOOGLE_OUTAGE_MIN and affected >= (
        GOOGLE_OUTAGE_RATIO * calendar_tenants
    )
    recovering = (
        not google_down
        and OpsAlert.objects.filter(
            Q(resolved_at__isnull=True) | Q(resolved_at__gte=now - OUTAGE_GRACE),
            kind=CALENDAR_OUTAGE,
        ).exists()
    )
    return OutageScope(
        provider_kinds,
        google_down or recovering,
        google_down,
        affected,
        calendar_tenants,
        calendar_ids,
    )


def _suppress_outages(
    findings: list[Finding], tenants: list[LoadedTenant], now: datetime
) -> list[Finding]:
    """One alert for a provider-wide outage instead of one per tenant: adds
    `calendar_outage` when Google is failing for many tenants, and flags as `suppressed`
    the per-tenant findings that the Meta, Telegram or Google outage explains."""
    scope = outage_scope(findings, tenants, now)
    out = [
        replace(f, suppressed=True)
        if f.tenant_id is not None and scope.explains(f.kind, f.tenant_id)
        else f
        for f in findings
    ]
    if scope.google_down:
        out.append(
            Finding(
                CALENDAR_OUTAGE,
                None,
                f"🔴 Google Calendar falla en {scope.affected} de {scope.calendar_tenants}"
                " negocios con calendario: las reservas se reintentan solas; las alertas por"
                " negocio quedan agrupadas en esta.",
            )
        )
    return out


def _pressure_findings(now: datetime) -> list[Finding]:
    """Sustained memory or load and swap in use. Memory and load need this run's reading
    and the previous sample (stored by `take_sample`) above the threshold, so a spike
    does not alert; swap in use is already a sustained condition."""
    out: list[Finding] = []
    previous = SystemSample.objects.order_by("-taken_at").first()
    if previous is not None and now - previous.taken_at > SAMPLE_MAX_AGE:
        previous = None  # the check was not running: no evidence of "sustained"
    mem = system.memory()
    if (
        mem is not None
        and mem > MEMORY_HIGH_PCT
        and previous is not None
        and (previous.mem_used_pct or 0) > MEMORY_HIGH_PCT
    ):
        out.append(
            Finding("memory_high", None, "🟠 Memoria por encima del 90 % de forma sostenida.")
        )
    load_limit = LOAD_PER_CPU * (os.cpu_count() or 1)
    current_load = system.load()
    if (
        current_load is not None
        and current_load > load_limit
        and previous is not None
        and (previous.load1 or 0) > load_limit
    ):
        out.append(
            Finding(
                "load_high",
                None,
                f"🟠 Carga del sistema por encima de {LOAD_PER_CPU:g} por CPU de forma sostenida.",
            )
        )
    swap = system.swap()
    if swap is not None and swap > SWAP_HIGH_PCT:
        out.append(Finding("swap_high", None, "🟠 Swap en uso por encima del 50 %."))
    return out


def _backup_findings(now: datetime) -> list[Finding]:
    """`backup.json` is written by `backup.sh` on every exit (hourly). No file at all is a
    server that has not backed up yet, not an alert."""
    status = system.read_backup_status(settings.OPS_STATE_DIR)
    if status is None:
        return []
    finished = system.parse_time(status.get("finished_at"))
    if status.get("ok") is False:
        return [
            Finding(
                "backup_stale",
                None,
                "🟠 El último backup terminó con error (`journalctl -u autobot-backup`).",
            )
        ]
    if finished is None or now - finished > BACKUP_STALE:
        return [
            Finding(
                "backup_stale",
                None,
                "🟠 Hace más de 3 horas que no termina un backup (el timer es horario).",
            )
        ]
    return []


def _tls_findings() -> list[Finding]:
    """Days left of the public certificate, checked about once a day (and every 15 min
    while it is a problem). No network call inside a transaction: none is open here."""
    host = urlsplit(settings.PUBLIC_URL).hostname
    if not host or host == "localhost" or host.endswith((".local", ".ngrok-free.app")):
        return []
    issues = health.daily("tls", lambda: health.tls_health(host))
    return [Finding(issue.code, None, f"{issue.severity} {issue.message}") for issue in issues]


def _alert_channel_broken(now: datetime) -> bool:
    """An open critical alert that has not reached the operator for ALERT_CHANNEL_GRACE:
    the Telegram alert channel itself is down (revoked token, wrong chat id)."""
    return OpsAlert.objects.filter(
        resolved_at__isnull=True,
        severity="critical",
        last_delivery__in=UNDELIVERED,
        first_seen_at__lt=now - ALERT_CHANNEL_GRACE,
    ).exists()


def _heartbeat(*, fail: bool) -> None:
    url = settings.HEALTHCHECKS_PING_URL
    if fail:
        parts = urlsplit(url)
        url = parts._replace(path=parts.path.rstrip("/") + "/fail").geturl()
    try:
        response = httpx.get(url, timeout=10)
        if not response.is_success:
            log.warning("healthchecks heartbeat rejected (HTTP %s)", response.status_code)
    except httpx.HTTPError:
        log.warning("healthchecks heartbeat unavailable")


def _failed_job_findings(
    cursor: Any, marks: dict[incidents.Key, datetime], now: datetime
) -> list[Finding]:
    """One `failed_job:<task>` event per task with jobs failed after its watermark."""
    floor = min(
        [now - incidents.BOOTSTRAP]
        + [at for (kind, _), at in marks.items() if kind.startswith("failed_job:")]
    )
    out = []
    for task, found in cases.failed_jobs(cursor, floor).items():
        after = incidents.bound(marks, f"failed_job:{task}", None, now)
        if found.last is None or found.last <= after:
            continue
        if after > floor:
            # A retry between the two queries may have emptied it: nothing to report.
            narrowed = cases.failed_jobs(cursor, after, task).get(task)
            if narrowed is None:
                continue
            found = narrowed
        out.append(
            Finding(
                f"failed_job:{task}",
                None,
                f"🟠 Trabajos fallidos: {incidents.task_label(task)} ({found.count}).",
                case_count=found.count,
                last_case_at=found.last,
            )
        )
    return out


def _restart_findings(services: list[containers.ServiceState], now: datetime) -> list[Finding]:
    """`container_restarted:<service>` is an event each time its restart count grows past
    the one stored in the latest incident of that service (`details.restart_count`). With
    no incident yet, a restart within RESTART_WINDOW counts. A recreated container (its
    count back to 0) only lowers the stored count; while its incident is open, `since` is
    rebased too, so the cases already counted stay and the count never goes negative."""
    out = []
    for row in services:
        kind = f"container_restarted:{row.service}"
        latest = OpsAlert.objects.filter(kind=kind).order_by("-first_seen_at").first()
        seen = latest.details.get("restart_count") if latest is not None else None
        count = row.restart_count
        if latest is not None and isinstance(seen, int) and count < seen:
            details = {**latest.details, "restart_count": count}
            if latest.resolved_at is None:
                details["since"] = count - latest.case_count
            latest.details = details
            latest.save(update_fields=["details"])
            continue
        if isinstance(seen, int):
            if count <= seen:
                continue
            since = seen
        elif (
            count > 0
            and row.status == "running"
            and row.started_at is not None
            and row.started_at >= now - containers.RESTART_WINDOW
        ):
            since = count - 1
        else:
            continue
        if latest is not None and latest.resolved_at is None:
            since = int(latest.details.get("since", since))
        oom = ", el último sin memoria" if row.oom_killed else ""
        out.append(
            Finding(
                f"container_restarted:{row.service}",
                None,
                f"🟠 Contenedor {row.service}: se ha reiniciado"
                f" ({count} reinicios desde su creación{oom}).",
                case_count=max(0, count - since),
                last_case_at=now,
                details={"restart_count": count, "since": since},
            )
        )
    return out


def collect(now: datetime | None = None) -> list[Finding]:
    """`now`: when this pass started (`sync_alerts` ignores the events reviewed since)."""
    findings: list[Finding] = []
    now = now or timezone.now()
    # Query the platform tables as fp_app: no customer data and no owner bypass.
    lags: list[queues.QueueLag] = []
    with connection.cursor() as cursor:
        try:
            with transaction.atomic():  # a savepoint: a failed query must not poison the rest
                lags = queues.queue_lags(cursor, now)
        except DatabaseError:
            # Typically the statement timeout under a huge backlog: the very moment the
            # lag matters. Say so instead of aborting the whole check (and its heartbeat).
            log.exception("queue lag query failed")
            findings.append(
                Finding(
                    "queue_lag_unknown",
                    None,
                    "🟠 No se pudo medir el atraso de las colas (consulta fallida o"
                    " demasiado lenta): puede haber una cola muy acumulada.",
                )
            )
        marks = _event_marks()
        findings.extend(_failed_job_findings(cursor, marks, now))
    # One snapshot feeds both: `inbound_delay` (conversations; 🔴) and `queue_lag:<queue>`
    # (everything else, plus running jobs that never finish).
    if any(
        lag.queue_name in queues.INBOUND_QUEUES
        and (age := lag.ready_age_s(now)) is not None
        and age > queues.INBOUND_DELAY_S
        for lag in lags
    ):
        findings.append(
            Finding("inbound_delay", None, "🔴 Trabajo inbound listo desde hace más de 2 minutos.")
        )
    findings.extend(_queue_lag_findings(lags, now))
    down = state.providers_down(now)
    if down:
        findings.append(
            Finding(
                "provider_outage",
                None,
                f"🟠 Proveedor de mensajería caído ({', '.join(down)}): los envíos esperan"
                " y se reintentan solos.",
            )
        )
    registry = get_registry()
    if registry.errors:
        findings.append(
            Finding("registry", None, "🔴 Hay configuraciones de tenants o secretos ilegibles.")
        )
    demo_wa_billable = 0
    # The most overdue health checks first, so what the budget leaves for the next run is
    # what is least late.
    snapshots = health.read_snapshots([t.id for t in registry.tenants])
    shared = Shared(
        live=all_live_jobs(),
        linked=set(
            OwnerLink.objects.filter(chat_id__isnull=False).values_list("tenant_id", flat=True)
        ),
        signals=state.read_many(
            (t.id, channel) for t in registry.tenants for channel in channels_for(t)
        ),
        snapshots=snapshots,
    )
    budget = health.HealthBudget(HEALTH_BUDGET_S)
    ordered = sorted(
        registry.tenants,
        key=lambda t: (
            -health.overdue_s(
                t.id, snapshots.get(t.id), now, required=health.tenant_required_template_keys(t)
            )
        ),
    )
    for tenant in ordered:
        # One tenant's exception must not abort the check of the others nor the heartbeat.
        tenant_findings: list[Finding] = []
        try:
            demo_wa_billable += _check_tenant(tenant, now, tenant_findings, marks, shared, budget)
        except Exception:
            log.exception("check of tenant %s failed", tenant.id)
            tenant_findings.append(
                Finding(
                    CHECK_FAILED,
                    tenant.id,
                    f"{tenant.slug}: 🟠 La comprobación del tenant ha fallado; mira los logs.",
                )
            )
        findings.extend(tenant_findings)
    if budget.skipped:
        log.info("health checks of %s tenants left for the next run (budget spent)", budget.skipped)
    _, month = _month(now)
    if demo_wa_billable > settings.DEMO_WHATSAPP_MONTHLY_ALERT_THRESHOLD and not (
        _billing_reviewed("billing:demo_wa", None, month)
    ):
        findings.append(
            Finding(
                "billing:demo_wa",
                None,
                f"🟡 {demo_wa_billable} mensajes facturables de la puerta WhatsApp de demo este"
                " mes, por encima del umbral mensual.",
                case_count=1,
                details={"month": month},
            )
        )
    for demo_channel, label in DEMO_LABELS.items():
        if cache.get(auth_flag_key(demo_channel)):
            findings.append(
                Finding(
                    f"auth:{demo_channel}",
                    None,
                    f"🔴 Bot de demo ({label}): envío rechazado por autenticación.",
                )
            )
    if cache.get(auth_flag_key("notify")):
        findings.append(
            Finding("bot:notify:auth", None, "🔴 Bot de avisos: envío rechazado por autenticación.")
        )
    for name, token, webhook_path in (
        ("demo_tg", settings.DEMO_TELEGRAM_TOKEN, DEMO_WEBHOOK_PATH),
        ("notify", settings.NOTIFY_BOT_TOKEN, NOTIFY_WEBHOOK_PATH),
    ):
        if token:
            expected = expected_webhook_url(webhook_path)
            issues = health.daily(
                f"bot:{name}",
                lambda token=token, expected=expected: health.telegram_health(
                    token, expected_url=expected
                ),
            )
            for issue in issues:
                findings.append(
                    Finding(
                        f"bot:{name}:{issue.code}",
                        None,
                        f"{issue.severity} Bot {name}: {issue.message}",
                    )
                )
    door_wa = door(Channel.DEMO_WA)
    if door_wa is not None:
        templates = _demo_wa_required_templates(registry.demo_tenants())
        issues = health.daily(
            "bot:demo_wa",
            lambda: health.whatsapp_health(door_wa.description, door_wa.secrets, templates),
            required={(t.name, t.language) for t in templates},
        )
        for issue in issues:
            findings.append(
                Finding(
                    f"bot:demo_wa:{issue.code}",
                    None,
                    f"{issue.severity} Bot de demo (WhatsApp): {issue.message}",
                )
            )
    # The container's `/` is the host's Docker filesystem (images, the PostgreSQL volume
    # and the backups' local temp under /srv/autobot/var, which backup.sh needs free for the
    # dump); /run/ops is the bind mount of /srv/autobot/var/state/ops, so it is measured too
    # in case `/srv` is a separate volume: the fullest one counts.
    disk_paths = ("/", str(settings.OPS_STATE_DIR))
    disk_readings = [used for used in map(system.disk, disk_paths) if used is not None]
    disk_used_pct = max(disk_readings, default=None)
    if disk_used_pct is not None and disk_used_pct > DISK_CRITICAL_PCT:
        findings.append(Finding("disk_critical", None, "🔴 Disco por encima del 95 %."))
    elif disk_used_pct is not None and disk_used_pct > DISK_WARNING_PCT:
        findings.append(Finding("disk", None, "🟠 Disco por encima del 80 %."))
    inode_readings = [used for used in map(system.inodes, disk_paths) if used is not None]
    inodes_used_pct = max(inode_readings, default=None)
    if inodes_used_pct is not None and inodes_used_pct > INODES_CRITICAL_PCT:
        findings.append(
            Finding("inodes_critical", None, "🔴 Inodos del disco por encima del 95 %.")
        )
    elif inodes_used_pct is not None and inodes_used_pct > INODES_WARNING_PCT:
        findings.append(Finding("inodes", None, "🟠 Inodos del disco por encima del 80 %."))
    findings.extend(_pressure_findings(now))
    findings.extend(_config_findings(now))
    if not settings.IS_LOCAL:
        findings.extend(_backup_findings(now))
        findings.extend(_tls_findings())
    if (
        PRUNE_ALERT_ENABLED
        and not settings.IS_LOCAL
        and system.prune_overdue(
            system.read_prune_status(settings.OPS_STATE_DIR), now, PRUNE_OVERDUE
        )
    ):
        findings.append(
            Finding(
                "backup_prune_overdue",
                None,
                "🟡 Hace más de 10 días que no se purgan las copias de seguridad"
                " (`make backup-prune`).",
            )
        )
    # In local there is no containers.sh timer: without this guard every check
    # would report containers_stale.
    if not settings.IS_LOCAL:
        assessment = containers.assess(
            containers.read_snapshot(settings.OPS_STATE_DIR),
            now=now,
            release_sha=settings.RELEASE_SHA,
        )
        findings.extend(Finding(kind, None, text) for kind, text in assessment.findings)
        if not assessment.stale:
            findings.extend(_restart_findings(assessment.services, now))
    return _suppress_outages(findings, registry.tenants, now)


def _reviewed_since(at: datetime) -> set[incidents.Key]:
    """The keys a person reviewed at or after `at`."""
    return set(
        OpsAlert.objects.filter(resolved_at__gte=at, auto_resolves=False)
        .exclude(resolved_by__in=incidents.PLATFORM_CLOSINGS)
        .exclude(resolved_by="")
        .values_list("kind", "tenant_id")
    )


def sync_alerts(findings: list[Finding], collected_at: datetime | None = None) -> None:
    """Open or update the incident of each finding; close the conditions no longer found.

    An event is closed by a person («Lo he revisado»), with one exception: an event whose
    cases come from a table and has none left (its failed jobs were retried, its rejected
    send turned out sent) closes as a platform closing (`auto`, no message, watermark
    unchanged, not a review); a later case opens a new period.

    `collected_at`: when `collect` started. An event reviewed since then is not opened
    again from these findings (counted before the review, they would be a spurious
    reopening)."""
    now = timezone.now()
    scope = outage_scope(findings, get_registry().tenants, now)
    seen: set[tuple[str, UUID | None]] = set()
    quiet: set[tuple[str, UUID | None]] = set()
    reviewed = _reviewed_since(collected_at) if collected_at is not None else set()
    for finding in findings:
        if finding.suppressed:
            quiet.add((finding.kind, finding.tenant_id))
            continue
        if (finding.kind, finding.tenant_id) in reviewed and incidents.is_event(finding.kind):
            seen.add((finding.kind, finding.tenant_id))
            continue
        extras: dict[str, Any] = {}
        if finding.case_count is not None:
            extras["case_count"] = finding.case_count
        if finding.last_case_at is not None:
            extras["last_case_at"] = finding.last_case_at
        if finding.details is not None:
            extras["details"] = finding.details
        send_ops_alert(finding.kind, finding.tenant_id, finding.text, **extras)
        seen.add((finding.kind, finding.tenant_id))
    # A tenant whose check failed was only partly evaluated: its other open alerts stay
    # open (neither confirmed nor cleared) until a complete check of it succeeds.
    unchecked = {f.tenant_id for f in findings if f.kind == CHECK_FAILED}
    open_alerts = OpsAlert.objects.filter(resolved_at__isnull=True)
    for alert in open_alerts:
        if alert.tenant_id in unchecked:
            continue
        key = (alert.kind, alert.tenant_id)
        if not alert.auto_resolves:
            if key not in seen and _table_event(alert.kind):
                # No live case left: closed by the platform. Only an open row: one a
                # person has just reviewed keeps its count and its review.
                OpsAlert.objects.filter(id=alert.id, resolved_at__isnull=True).update(
                    case_count=0, resolved_at=now, resolved_by="auto"
                )
            continue
        # Explained by an outage with its own alert, even if its finding has just gone
        # (the tenants recover together): resolved without a message of its own.
        if key in quiet or (
            key not in seen
            and alert.tenant_id is not None
            and scope.explains(alert.kind, alert.tenant_id)
        ):
            resolve_alert(alert, by="outage", notify=False)
        elif key not in seen:
            # «✅ Resuelta» only closes a loop the operator saw open: not for an opening
            # that was throttled or never pushed.
            resolve_alert(
                alert,
                by="auto",
                notify=alert.severity == "critical"
                and alert.last_delivery not in ("throttled", "panel"),
            )
    retry_undelivered(now)


def _table_event(kind: str) -> bool:
    info = incidents.kind_info(kind)
    return info.nature == "event" and info.cases is not None


def take_sample() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_database_size(current_database())")
        (db_bytes,) = cursor.fetchone()
    SystemSample.objects.create(
        cpu_pct=system.cpu_percent(),
        mem_used_pct=system.memory(),
        load1=system.load(),
        disk_used_pct=system.disk(),
        db_bytes=db_bytes,
    )
    SystemSample.objects.filter(taken_at__lt=timezone.now() - SAMPLE_RETENTION).delete()
    followers.purge_stale(timezone.now())


def run() -> None:
    started = timezone.now()
    sync_alerts(collect(started), collected_at=started)
    take_sample()
    # No finally: a failed DB/global check must prevent a success heartbeat.
    if settings.HEALTHCHECKS_PING_URL:
        broken = _alert_channel_broken(timezone.now())
        if broken:
            log.error("alert channel broken: critical alert undelivered, sending /fail ping")
        _heartbeat(fail=broken)
