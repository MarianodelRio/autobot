"""`GET overview`: the whole Resumen screen in one call.

Every query here crosses tenants, so it runs `.using("owner")` explicitly — this is
panel service code, not a tenant's own request. Figures grouped by tenant are grouped
by `tenant_id` in SQL, never fetched one tenant at a time; the one exception is the
handful of queries repeated per distinct tenant timezone ("mes en curso" uses each
tenant's own zone for its own figures), bounded by how many timezones are actually in
use, not by how many tenants there are.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Count, OuterRef, Subquery, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from ninja import Schema

from autobot.ops import health, incidents, system
from autobot.ops.incidents import Incident, Severity
from autobot.ops.models import OpsAlert
from autobot.ops.status import tenant_status
from autobot.panel.services.month import MADRID, MonthAggregates, month_aggregates
from autobot.panel.services.system import tls_days_left
from autobot.runtime.models import InboundEvent, MetricEvent, OutboundMessage
from autobot.runtime.summary import month_to_date
from autobot.tenancy.models import Tenant
from autobot.tenancy.registry import LoadedTenant, get_registry

MAX_PROBLEMS = 5
MAX_RECENT_ALERTS = 5
METRIC_LABELS: dict[str, str] = {
    "schedule_query": "Consultas de horario",
}


class DayCount(Schema):
    date: date
    inbound: int
    outbound: int


class MetricTotal(Schema):
    pack: str
    kind: str
    label: str
    total: Decimal


class MonthSummary(Schema):
    start: datetime
    inbound: int
    outbound: int
    users: int
    billable: int
    cost_eur: Decimal
    by_day: list[DayCount]
    metrics: list[MetricTotal]


class TenantCounts(Schema):
    active: int
    onboarding: int
    paused: int
    demos: int
    total: int


class ProblemBrief(Schema):
    text: str
    tenant: str | None
    link: str | None


class StatusBlock(Schema):
    # From the open incidents and the tenants' health: a 🟡 one gives `notice`, never more.
    level: Literal["ok", "notice", "warning", "critical"]
    problems: list[ProblemBrief]


class SystemBrief(Schema):
    cpu_pct: float | None
    mem_used_pct: float | None
    disk_used_pct: float | None
    last_backup_at: datetime | None
    backup_ok: bool | None
    tls_days_left: int | None
    release: str
    deployed_at: datetime | None


class AlertBrief(Schema):
    id: UUID
    kind: str
    tenant: str | None
    severity: Severity
    title: str
    text: str
    occurred_at: datetime
    resolved: bool


class TenantRow(Schema):
    slug: str
    name: str
    pack: str
    channel: Literal["whatsapp", "telegram", "demo"]
    status: str
    health: str
    health_reasons: list[str]
    health_checked_at: datetime | None
    inbound_month: int
    outbound_month: int
    cost_eur_month: Decimal
    last_activity_at: datetime | None


class Overview(Schema):
    generated_at: datetime
    status: StatusBlock
    tenants: TenantCounts
    month: MonthSummary
    tenant_rows: list[TenantRow]
    incidents_open: int
    system: SystemBrief
    recent_alerts: list[AlertBrief]


def _active_tenants() -> list[LoadedTenant]:
    return [t for t in get_registry().tenants if t.document.status != "offboarded"]


def _open_incidents() -> list[Incident]:
    return incidents.open_incidents(using="owner")


def _channel_label(tenant: LoadedTenant) -> Literal["whatsapp", "telegram", "demo"]:
    if tenant.document.channel is not None:
        return tenant.document.channel.type
    return "demo"


def _tenant_months(now: datetime, tenants: list[LoadedTenant]) -> dict[UUID, MonthAggregates]:
    """The month so far of each tenant, from the start of that month in its own zone."""
    by_tz: dict[ZoneInfo, list[LoadedTenant]] = defaultdict(list)
    for tenant in tenants:
        by_tz[tenant.info.timezone].append(tenant)
    month: dict[UUID, MonthAggregates] = {}
    for tz, group in by_tz.items():
        start, _ = month_to_date(now, tz)
        month.update(month_aggregates([t.id for t in group], start))
    return month


def tenant_rows(
    now: datetime,
    open_now: list[Incident] | None = None,
    months: dict[UUID, MonthAggregates] | None = None,
) -> list[TenantRow]:
    """One `TenantRow` per non-offboarded tenant. Reused by `GET tenants`. `open_now` and
    `months` (`_tenant_months`): the open incidents and the month, when the caller
    already read them."""
    tenants = _active_tenants()
    open_now = _open_incidents() if open_now is None else open_now
    month = _tenant_months(now, tenants) if months is None else months

    all_ids = [t.id for t in tenants]
    # One correlated sub-select per tenant, each served by the (tenant, received_at) /
    # (tenant, sent_at) indexes with a single probe: the cost follows the number of tenants,
    # never the number of messages (a GROUP BY tenant_id would read the whole table).
    latest = {
        row["id"]: row
        for row in Tenant.objects.using("owner")
        .filter(id__in=all_ids)
        .annotate(
            received=Subquery(
                InboundEvent.objects.using("owner")
                .filter(tenant_id=OuterRef("pk"))
                .order_by("-received_at")
                .values("received_at")[:1]
            ),
            sent=Subquery(
                OutboundMessage.objects.using("owner")
                .filter(tenant_id=OuterRef("pk"), status="sent", sent_at__isnull=False)
                .order_by("-sent_at")
                .values("sent_at")[:1]
            ),
        )
        .values("id", "received", "sent")
    }

    snapshots = health.read_snapshots(all_ids)
    rows = []
    for tenant in tenants:
        status = tenant_status(tenant, incidents=open_now, snapshots=snapshots)
        snapshot = snapshots[tenant.id]
        figures = month[tenant.id]
        received = latest.get(tenant.id, {}).get("received")
        sent = latest.get(tenant.id, {}).get("sent")
        last_activity = max((d for d in (received, sent) if d is not None), default=None)
        rows.append(
            TenantRow(
                slug=tenant.slug,
                name=tenant.document.name,
                pack=tenant.document.pack,
                channel=_channel_label(tenant),
                status=tenant.document.status,
                health=status.level,
                health_reasons=status.reasons,
                health_checked_at=snapshot.checked_at if snapshot is not None else None,
                inbound_month=figures.inbound,
                outbound_month=figures.outbound,
                cost_eur_month=figures.cost_eur,
                last_activity_at=last_activity,
            )
        )
    return rows


def _tenant_counts(tenants: list[LoadedTenant]) -> TenantCounts:
    active = onboarding = paused = demos = 0
    for tenant in tenants:
        if tenant.is_demo:
            demos += 1
        elif tenant.document.status == "active":
            active += 1
        elif tenant.document.status == "onboarding":
            onboarding += 1
        elif tenant.document.status == "paused":
            paused += 1
    return TenantCounts(
        active=active, onboarding=onboarding, paused=paused, demos=demos, total=len(tenants)
    )


@dataclass(frozen=True)
class _GlobalMonth:
    inbound: int
    outbound: int
    users: int
    billable: int
    cost_eur: Decimal
    by_day: list[DayCount]
    metrics: list[MetricTotal]


def _global_month(
    now: datetime, tenants: list[LoadedTenant], months: dict[UUID, MonthAggregates]
) -> tuple[datetime, _GlobalMonth]:
    """The platform's month, counted from the start of the month in Madrid. The tenants of
    another zone have another start, so they are read again; the rest come from `months`."""
    start, _ = month_to_date(now, MADRID)
    ids = [t.id for t in tenants]
    pack_by_id = {t.id: t.document.pack for t in tenants}

    others = [t.id for t in tenants if t.info.timezone != MADRID]
    per_tenant = [
        *(months[t.id] for t in tenants if t.info.timezone == MADRID),
        *(month_aggregates(others, start).values() if others else ()),
    ]
    inbound = sum(m.inbound for m in per_tenant)
    outbound = sum(m.outbound for m in per_tenant)
    users = sum(m.users for m in per_tenant)
    billable = sum(m.billable for m in per_tenant)
    # Per-tenant costs, already rounded, summed — so the Clientes table adds up.
    cost_eur = sum((m.cost_eur for m in per_tenant), Decimal(0))
    outbound_qs = OutboundMessage.objects.using("owner").filter(
        tenant_id__in=ids, status="sent", sent_at__gte=start
    )

    inbound_by_day: dict[date, int] = dict(
        InboundEvent.objects.using("owner")
        .filter(tenant_id__in=ids, kind="message", received_at__gte=start)
        .annotate(day=TruncDate("received_at", tzinfo=MADRID))
        .values("day")
        .annotate(total=Count("id"))
        .values_list("day", "total")
    )
    outbound_by_day: dict[date, int] = dict(
        outbound_qs.annotate(day=TruncDate("sent_at", tzinfo=MADRID))
        .values("day")
        .annotate(total=Count("id"))
        .values_list("day", "total")
    )
    days = sorted(set(inbound_by_day) | set(outbound_by_day))
    by_day = [
        DayCount(date=day, inbound=inbound_by_day.get(day, 0), outbound=outbound_by_day.get(day, 0))
        for day in days
    ]

    metric_totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for row in (
        MetricEvent.objects.using("owner")
        .filter(tenant_id__in=ids, created_at__gte=start)
        .values("tenant_id", "kind")
        .annotate(total=Sum("value"))
    ):
        pack = pack_by_id.get(row["tenant_id"])
        if pack is not None:
            metric_totals[(pack, row["kind"])] += row["total"]
    metrics = [
        MetricTotal(pack=pack, kind=kind, label=METRIC_LABELS.get(kind, kind), total=total)
        for (pack, kind), total in sorted(metric_totals.items())
    ]

    return start, _GlobalMonth(
        inbound=inbound,
        outbound=outbound,
        users=users,
        billable=billable,
        cost_eur=cost_eur,
        by_day=by_day,
        metrics=metrics,
    )


def _recent_alerts() -> list[AlertBrief]:
    alerts = OpsAlert.objects.using("owner").order_by("-last_seen_at")[:MAX_RECENT_ALERTS]
    by_id = {t.id: t.slug for t in get_registry().tenants}
    return [
        AlertBrief(
            id=alert.id,
            kind=alert.kind,
            tenant=by_id.get(alert.tenant_id) if alert.tenant_id else None,
            severity=incidents.as_severity(alert.severity),
            title=incidents.kind_info(alert.kind).title,
            text=alert.text,
            occurred_at=alert.last_seen_at,
            resolved=alert.resolved_at is not None,
        )
        for alert in alerts
    ]


def build_overview(now: datetime | None = None) -> Overview:
    now = now or timezone.now()
    tenants = _active_tenants()
    # One read of the open incidents feeds the tenant levels, the count and the problems.
    open_now = _open_incidents()
    months = _tenant_months(now, tenants)
    rows = tenant_rows(now, open_now, months)
    start, month = _global_month(now, tenants, months)

    backup = system.read_backup_status(settings.OPS_STATE_DIR)
    deploys = system.read_deploys(settings.OPS_STATE_DIR, limit=1)
    deployed_at = None
    if deploys:
        try:
            deployed_at = datetime.fromisoformat(deploys[-1]["at"])
        except KeyError, ValueError:
            deployed_at = None
    last_backup_at = None
    backup_ok = None
    if backup is not None:
        backup_ok = backup.get("ok")
        try:
            last_backup_at = datetime.fromisoformat(backup["finished_at"])
        except KeyError, ValueError:
            last_backup_at = None

    # The same open incidents as Incidencias and the sidebar (ADR-031): a reviewed event
    # or an old failed send no longer raises the level.
    incidents_open = len(open_now)
    by_slug = {t.id: t.slug for t in tenants}
    level = incidents.level(
        [*(i.severity for i in open_now), *(r.health for r in rows if r.health != "unknown")]
    )

    problems: list[ProblemBrief] = []
    for incident in open_now:  # most severe and most recent first
        if incident.severity not in ("critical", "warning"):
            continue
        slug = by_slug.get(incident.tenant_id) if incident.tenant_id else None
        problems.append(
            ProblemBrief(
                text=incident.row.text, tenant=slug, link=f"/clientes/{slug}" if slug else None
            )
        )
    # A tenant's reasons include its incidents' titles, already listed above.
    titles = {(i.tenant_id, i.title) for i in open_now}
    ids = {t.slug: t.id for t in tenants}
    for row in rows:
        if row.health in ("critical", "warning"):
            problems.extend(
                ProblemBrief(
                    text=f"{row.slug}: {reason}", tenant=row.slug, link=f"/clientes/{row.slug}"
                )
                for reason in row.health_reasons
                if (ids.get(row.slug), reason) not in titles
            )
    problems = problems[:MAX_PROBLEMS]

    return Overview(
        generated_at=now,
        status=StatusBlock(level=level, problems=problems),
        tenants=_tenant_counts(tenants),
        month=MonthSummary(
            start=start,
            inbound=month.inbound,
            outbound=month.outbound,
            users=month.users,
            billable=month.billable,
            cost_eur=month.cost_eur,
            by_day=month.by_day,
            metrics=month.metrics,
        ),
        tenant_rows=rows,
        incidents_open=incidents_open,
        system=SystemBrief(
            cpu_pct=system.cpu_percent(),
            mem_used_pct=system.memory(),
            disk_used_pct=system.disk(),
            last_backup_at=last_backup_at,
            backup_ok=backup_ok,
            tls_days_left=tls_days_left(),
            release=settings.RELEASE_SHA,
            deployed_at=deployed_at,
        ),
        recent_alerts=_recent_alerts(),
    )
