"""Activation checks run provider health before any configuration write transaction."""

from dataclasses import dataclass
from uuid import UUID

from autobot.ops import health
from autobot.ops.status import tenant_status
from autobot.runtime.models import InboundEvent, OwnerLink
from autobot.tenancy import store
from autobot.tenancy.registry import LoadedTenant, load_registry
from autobot.tenancy.schema import Channel, WhatsAppChannel
from autobot.tenancy.tx import tenant_tx
from packs import registry as packs_registry


@dataclass(frozen=True)
class Item:
    key: str
    label: str
    ok: bool
    blocking: bool
    detail: str


@dataclass(frozen=True)
class Checklist:
    items: list[Item]

    @property
    def blocking(self) -> list[str]:
        return [item.key for item in self.items if item.blocking and not item.ok]


def _channel_complete(channel: Channel | None) -> bool:
    # `complete` alone (app_id/waba_id/phone_number_id) still leaves a WhatsApp tenant
    # without `display_phone`, so no public link and no QR (tenancy.links.channel_link):
    # the checklist must not call that "ok".
    return (
        channel is not None
        and channel.complete
        and (not isinstance(channel, WhatsAppChannel) or bool(channel.display_phone))
    )


def _privacy_complete(tenant: LoadedTenant) -> bool:
    """The privacy line cites `privacy.policy_url`. Only a warning: a business may inform
    its customers some other way, and then the line goes without a link."""
    document = tenant.document
    return bool(document.privacy and document.privacy.policy_url)


def _health_issues(
    tenant: LoadedTenant, refresh: bool
) -> tuple[bool, list[health.Issue], frozenset[tuple[str, str]] | None]:
    """Whether the health is known, its issues (the cache holds them when not
    refreshing), and which WhatsApp template keys that result covers (AC-05; `None`:
    unknown, or every template the pack declares)."""
    if refresh:
        issues = health.daily_tenant_health(tenant, force=True)
    else:
        snapshot = health.read_snapshot(tenant.id)
        if snapshot is None:
            return False, [], None
        issues = snapshot.issues
    snapshot = health.read_snapshot(tenant.id)
    return True, issues, snapshot.covered if snapshot is not None else None


def _tester_wrote(tenant_id: UUID) -> bool:
    with tenant_tx(tenant_id):
        # A message from a stranger during onboarding is saved but ignored
        # (runtime.inbound), not answered: it must not count as a tester.
        return (
            InboundEvent.objects.filter(tenant_id=tenant_id, channel="main", kind="message")
            .exclude(status=InboundEvent.Status.IGNORED)
            .exists()
        )


_TEMPLATE_BLOCKING_CODES = frozenset(
    {"templates", "auth", "whatsapp_unavailable", "whatsapp_response"}
)


def checklist(slug: str, *, refresh: bool = True) -> Checklist:
    """`refresh=True` (activating, and the panel's «Comprobar») asks the providers now.
    `refresh=False` (the panel's plain reads) only looks at the cached health: a page
    load must not call Meta, Telegram or Google, and an unchecked health counts as
    pending, never as ok."""
    sources = store.current_sources()
    store.find_source(slug, sources)
    tenant = load_registry(sources, packs_registry.PACKS).by_slug.get(slug)
    valid = tenant is not None and not tenant.is_degraded and not tenant.ambiguous
    channel_ok = secrets_ok = healthy = templates_ok = inbound = owner = privacy_ok = False
    no_templates_needed = False
    templates_checked = checked = True
    if tenant is not None:
        channel = tenant.document.channel
        channel_ok = _channel_complete(channel)
        privacy_ok = _privacy_complete(tenant)
        secrets_ok = tenant.secrets is not None and not any(
            "decrypt" in issue for issue in tenant.main_disabled
        )
        checked, issues, covered = _health_issues(tenant, refresh)
        healthy = checked and tenant_status(tenant).level != "critical"
        required_templates = tenant.pack.templates_for(tenant.config) if tenant.pack else None
        required_keys = (
            {(t.name, t.language) for t in required_templates}
            if required_templates is not None
            else set()
        )
        no_templates_needed = (
            tenant.pack is not None
            and isinstance(channel, WhatsAppChannel)
            and not required_templates
        )
        if tenant.pack is None:
            templates_ok = templates_checked = False
        elif not isinstance(channel, WhatsAppChannel):
            templates_ok = templates_checked = checked
        elif no_templates_needed:
            templates_ok = templates_checked = True
        else:
            templates_checked = checked and (covered is None or required_keys <= covered)
            templates_ok = templates_checked and not any(
                issue.code in _TEMPLATE_BLOCKING_CODES for issue in issues
            )
        inbound = _tester_wrote(tenant.id)
        owner = OwnerLink.objects.filter(tenant_id=tenant.id, chat_id__isnull=False).exists()
    rows = [
        ("document", "Documento válido y sin degradación", valid, True),
        ("channel", "Ids de canal completos", channel_ok, True),
        ("secrets", "Secretos presentes y legibles", secrets_ok, True),
        ("health", "Salud del canal sin problemas críticos", healthy, True),
        ("templates", "Plantillas de WhatsApp aprobadas", templates_ok, True),
        (
            "privacy",
            "Privacidad: enlace a la política de privacidad",
            privacy_ok,
            False,
        ),
        ("tester", "Algún tester ha escrito por el canal principal", inbound, True),
        ("owner", "Dueño enlazado", owner, False),
    ]

    def detail(key: str, ok: bool) -> str:
        if key == "templates" and no_templates_needed:
            return "No hacen falta: este negocio no envía avisos con plantilla."
        if ok:
            return "Comprobado"
        if key == "health" and not checked:
            return "Sin comprobar: pulsa «Comprobar»."
        if key == "templates" and not templates_checked:
            return "Sin comprobar: pulsa «Comprobar»."
        return "Pendiente"

    return Checklist(
        [Item(key, label, ok, blocking, detail(key, ok)) for key, label, ok, blocking in rows]
    )
