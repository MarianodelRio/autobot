"""Runtime tables.

Every table with `tenant_id` has RLS (initial migration). Children point to their parent
through a composite foreign key `(tenant_id, x_id) → x(tenant_id, id)`, so a row can never
reference another tenant's row. Django has no composite foreign keys: the relation is a
`ForeignKey(db_constraint=False)` for the ORM and the constraint is created in SQL.
"""

import uuid

from django.db import models
from django.db.models.functions import Coalesce

from autobot.tenancy.models import OwnerBoundedChange, Tenant


class Channel(models.TextChoices):
    MAIN = "main"
    DEMO_TG = "demo_tg"
    DEMO_WA = "demo_wa"


DEMO_CHANNELS = (Channel.DEMO_TG, Channel.DEMO_WA)


class TenantScoped(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    # No index of its own: every table has a unique constraint starting with tenant_id.
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="+", db_index=False)

    class Meta:
        abstract = True

    def __str__(self) -> str:
        # Only the id: rows hold personal data that must not leak into logs or the Admin.
        return f"{self._meta.model_name} {self.id}"


def _tenant_and_id(table: str) -> models.UniqueConstraint:
    return models.UniqueConstraint(fields=["tenant", "id"], name=f"{table}_tenant_id_uniq")


class Contact(TenantScoped):
    channel = models.CharField(max_length=8, choices=Channel)
    external_id = models.CharField(max_length=160)  # BSUID, phone or Telegram id
    phone_e164 = models.CharField(max_length=16, null=True, blank=True)  # noqa: DJ001 (NULL = unknown)
    display_name = models.CharField(max_length=200, blank=True, default="", db_default="")
    unreachable = models.BooleanField(default=False, db_default=False)
    last_activity_at = models.DateTimeField(null=True, blank=True)
    # When the first-layer privacy notice was sent; NULL = not yet (the contact is
    # informed once; forgetting the contact deletes the row, so it is informed again).
    notice_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "contact"
        indexes = [
            models.Index(
                fields=["tenant", "last_activity_at", "created_at"], name="contact_retention_idx"
            ),
            # The panel's contact list: (created_at desc, id desc) within a tenant.
            models.Index(fields=["tenant", "created_at", "id"], name="contact_panel_list_idx"),
        ]
        constraints = [
            _tenant_and_id("contact"),
            models.UniqueConstraint(
                fields=["tenant", "channel", "external_id"], name="contact_external_id_uniq"
            ),
        ]


class Conversation(TenantScoped):
    contact = models.ForeignKey(
        Contact, on_delete=models.CASCADE, db_constraint=False, db_index=False, related_name="+"
    )  # covered by UNIQUE(tenant_id, contact_id)
    state = models.JSONField(default=dict)
    state_version = models.IntegerField(null=True, blank=True)
    last_inbound_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    # An operation the pack asked to continue later (ADR-033): the event it started with and
    # the moment its window ends. Platform-owned, outside `state`, so the menu, the 30 min
    # expiry and a version change cannot erase it.
    pending_event_id = models.UUIDField(null=True, blank=True)
    pending_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "conversation"
        indexes = [
            models.Index(
                fields=["pending_until"],
                name="conversation_pending_idx",
                condition=models.Q(pending_until__isnull=False),
            ),
        ]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "contact"], name="conversation_contact_uniq"),
        ]


class InboundEvent(TenantScoped):
    class Kind(models.TextChoices):
        MESSAGE = "message"
        STATUS = "status"

    class Status(models.TextChoices):
        PENDING = "pending"
        DONE = "done"
        FAILED = "failed"
        IGNORED = "ignored"

    channel = models.CharField(max_length=8, choices=Channel)
    kind = models.CharField(max_length=8, choices=Kind)
    provider_event_id = models.CharField(max_length=200)
    effect_state = models.JSONField(default=dict, db_default={})
    payload = models.JSONField(null=True)  # emptied after 30 days
    status = models.CharField(max_length=8, choices=Status)
    error = models.TextField(blank=True, default="", db_default="")
    received_at = models.DateTimeField()
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "inbound_event"
        indexes = [
            models.Index(fields=["tenant", "received_at"], name="inbound_retention_idx"),
            # The cross-tenant activity feed and the "last message" probes (no tenant filter).
            models.Index(fields=["received_at", "id"], name="inbound_feed_idx"),
            # The stuck-event sweep.
            models.Index(
                fields=["tenant", "received_at"],
                condition=models.Q(status="pending"),
                name="inbound_pending_idx",
            ),
        ]
        constraints = [
            _tenant_and_id("inbound_event"),
            models.UniqueConstraint(
                fields=["tenant", "channel", "provider_event_id"],
                name="inbound_event_provider_uniq",
            ),
        ]


class OutboundMessage(TenantScoped):
    class Kind(models.TextChoices):
        REPLY = "reply"
        PROACTIVE = "proactive"

    class Status(models.TextChoices):
        PENDING = "pending"
        SENDING = "sending"
        SENT = "sent"
        FAILED = "failed"
        UNKNOWN = "unknown"
        EXPIRED = "expired"  # not delivered in time (ADR-024); never sent
        DISCARDED = "discarded"  # a person decided not to send it (ADR-031); final

    contact = models.ForeignKey(
        Contact, on_delete=models.CASCADE, db_constraint=False, related_name="+"
    )
    channel = models.CharField(max_length=8, choices=Channel)
    idem_key = models.TextField()  # may hold a gcal_id (up to 1,024 characters)
    seq = models.IntegerField(default=0, db_default=0)
    kind = models.CharField(max_length=10, choices=Kind)
    payload = models.JSONField(null=True)  # common Reply/ProactiveMessage; emptied after 30 days
    status = models.CharField(
        max_length=10, choices=Status, default=Status.PENDING, db_default=Status.PENDING
    )
    unknown_at = models.DateTimeField(null=True, blank=True)
    # When it became `failed` (ADR-031: an incident's case time is when it became a
    # failure, not when it was created). NULL on rows from before it existed.
    failed_at = models.DateTimeField(null=True, blank=True)
    # Until when it may still be sent (ADR-024); NULL on rows from before it existed, which
    # never expire. Past it, the message is left `expired` instead of delivered.
    expires_at = models.DateTimeField(null=True, blank=True)
    # The pack's `SendProactive.not_after`, kept so a person's resend of an `expired`
    # reminder never outlives its usefulness; NULL on replies and on older rows.
    not_after = models.DateTimeField(null=True, blank=True)
    attempts = models.IntegerField(default=0, db_default=0)
    # Times `reconcile_unknown` resent it after an ambiguous send (ADR-026): at most 1. A
    # person's resend also sets it, so a decision of theirs is never doubled by the platform.
    ambiguous_resends = models.SmallIntegerField(default=0, db_default=0)
    # NULL until the provider answers
    provider_message_id = models.CharField(max_length=200, null=True, blank=True)  # noqa: DJ001
    pricing_category = models.CharField(max_length=32, null=True, blank=True)  # noqa: DJ001
    billable = models.BooleanField(null=True)
    last_error = models.TextField(blank=True, default="", db_default="")
    inbound_event = models.ForeignKey(
        InboundEvent,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_constraint=False,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "outbound_message"
        constraints = [
            models.UniqueConstraint(fields=["tenant", "idem_key"], name="outbound_idem_key_uniq"),
        ]
        indexes = [
            models.Index(fields=["tenant", "created_at"], name="outbound_retention_idx"),
            models.Index(fields=["tenant", "sent_at"], name="outbound_sent_idx"),
            # Cross-tenant activity feed and "last sent" probe (no tenant filter).
            models.Index(fields=["created_at", "id"], name="outbound_feed_idx"),
            models.Index(
                fields=["sent_at"],
                condition=models.Q(sent_at__isnull=False),
                name="outbound_sent_feed_idx",
            ),
            models.Index(
                fields=["tenant", "unknown_at"],
                condition=models.Q(status="unknown"),
                name="outbound_unknown_idx",
            ),
            models.Index(
                fields=["tenant", "created_at"],
                condition=models.Q(status="pending"),
                name="outbound_pending_idx",
            ),
            # apply_status looks a message up by the provider id
            models.Index(fields=["tenant", "provider_message_id"], name="outbound_provider_id_idx"),
            # The stuck-send sweep (`pending` and `sending` together). `outbound_pending_idx`
            # stays: the previous version still relies on it.
            models.Index(
                fields=["tenant", "created_at"],
                condition=models.Q(status__in=("pending", "sending")),
                name="outbound_live_idx",
            ),
            # `ops.cases.rejected_pairs`: the case time is an expression, so the range of
            # `outbound_retention_idx` cannot serve it.
            models.Index(
                models.F("tenant"),
                Coalesce(models.F("failed_at"), models.F("created_at")),
                condition=models.Q(status="failed"),
                name="outbound_failed_idx",
            ),
        ]


class Notification(TenantScoped):
    class Status(models.TextChoices):
        PENDING = "pending"
        SENT = "sent"
        FAILED = "failed"
        # The tenant's owner has no chat linked: kept (not failed) until they link one, then
        # queued if still younger than NOTICE_TTL, else expired (ADR-026).
        HELD = "held"
        EXPIRED = "expired"  # older than NOTICE_TTL when it could be sent: stale, not sent

    class Audience(models.TextChoices):
        OWNER = "owner"  # the business owner's chat (OwnerLink.chat_id)

    idem_key = models.TextField()
    audience = models.CharField(
        max_length=8, choices=Audience, default=Audience.OWNER, db_default=Audience.OWNER
    )
    kind = models.CharField(max_length=64)
    # Null for a notification not about one contact (the monthly owner summary);
    # `privacy.forget` relies on this cascade to erase a contact's name from `text`.
    contact = models.ForeignKey(
        Contact,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        db_constraint=False,
        related_name="+",
    )
    text = models.TextField()
    status = models.CharField(
        max_length=8, choices=Status, default=Status.PENDING, db_default=Status.PENDING
    )
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    # When it became `failed` or `expired` (ADR-031: the case time of `notification_failed`).
    # NULL on rows from before it existed and while it is not one of those.
    failed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "notification"
        indexes = [
            models.Index(fields=["tenant", "created_at"], name="notification_retention_idx"),
            models.Index(fields=["created_at", "id"], name="notification_feed_idx"),
            # `ops.cases.lost_notices`: the case time is an expression.
            models.Index(
                models.F("tenant"),
                Coalesce(models.F("failed_at"), models.F("created_at")),
                condition=models.Q(status__in=("failed", "expired")),
                name="notification_lost_idx",
            ),
            # Held owner notices: the expiry in `reconcile` and the release when the owner links.
            models.Index(
                fields=["tenant", "created_at"],
                condition=models.Q(status="held"),
                name="notification_held_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "idem_key"], name="notification_idem_key_uniq"
            ),
        ]


class MetricEvent(TenantScoped):
    """A pack business event for the owner's periodic summary
    (`autobot.runtime.summary`). No phone, user id or free text: only `kind` (a fixed
    string chosen by the pack's `RecordMetric` action) and `value`."""

    kind = models.CharField(max_length=64)
    value = models.DecimalField(max_digits=12, decimal_places=2)
    idem_key = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "metric_event"
        indexes = [
            models.Index(fields=["tenant", "kind", "created_at"], name="metric_event_kind_idx")
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "idem_key"], name="metric_event_idem_key_uniq"
            ),
        ]


# ── Demo doors tables: platform-level ──


class DemoEvent(models.Model):
    """A message received by a demo door, before the selector knows its tenant.
    No tenant_id and no RLS: the tenant is not known yet."""

    class Status(models.TextChoices):
        PENDING = "pending"
        DONE = "done"
        FAILED = "failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    channel = models.CharField(max_length=8, choices=Channel)  # demo_tg | demo_wa
    provider_event_id = models.CharField(max_length=200)  # update_id or wamid
    payload = models.JSONField()  # the item, as inbound_event.payload
    status = models.CharField(
        max_length=8, choices=Status, default=Status.PENDING, db_default=Status.PENDING
    )
    received_at = models.DateTimeField()

    class Meta:
        db_table = "demo_event"
        indexes = [models.Index(fields=["received_at"], name="demo_event_retention_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["channel", "provider_event_id"], name="demo_event_provider_uniq"
            ),
        ]

    def __str__(self) -> str:
        return f"demo_event {self.id}"


class DemoSession(models.Model):
    """The demo business a person picked, per door. No RLS: it belongs to the
    platform, not to the demo tenant it points to."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    channel = models.CharField(max_length=8, choices=Channel)
    external_id = models.CharField(max_length=160)  # id de Telegram, BSUID o teléfono
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="+")
    selected_at = models.DateTimeField()

    class Meta:
        db_table = "demo_session"
        indexes = [models.Index(fields=["selected_at"], name="demo_session_retention_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["channel", "external_id"], name="demo_session_channel_external_uniq"
            ),
        ]

    def __str__(self) -> str:
        return f"demo_session {self.id}"  # never the external id


class DemoInvite(models.Model):
    """A capped, expiring invitation to a demo door (ADR-006 amendment): redeeming
    its code grants access without editing DEMO_TELEGRAM_USERS/DEMO_WHATSAPP_USERS by
    hand. Created from the panel (`autobot.panel.services.demo_invites`), always with
    `.using("owner")`. No RLS: belongs to the platform, like DemoSession. The code is a
    bearer credential (SENSITIVE_TABLES, autobot/db/grants.py)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    code = models.CharField(max_length=24, unique=True)
    note = models.CharField(max_length=200, blank=True, default="")
    max_uses = models.PositiveIntegerField(default=1)
    uses = models.PositiveIntegerField(default=0, db_default=0)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "demo_invite"

    def __str__(self) -> str:
        return f"demo_invite {self.id}"  # never the code


class DemoAccessGrant(models.Model):
    """An identity that redeemed a `DemoInvite`, per door: `doors.allowed()` checks
    this in addition to the closed list in settings. No RLS: platform-owned, like
    DemoSession. Not sensitive on its own (an external id, like demo_session)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    channel = models.CharField(max_length=8, choices=Channel)
    external_id = models.CharField(max_length=160)  # id de Telegram, BSUID o teléfono
    invite = models.ForeignKey(
        DemoInvite,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_constraint=False,
        related_name="+",
    )
    granted_at = models.DateTimeField()
    expires_at = models.DateTimeField(null=True, blank=True)  # copied from the invite

    class Meta:
        db_table = "demo_access_grant"
        constraints = [
            models.UniqueConstraint(
                fields=["channel", "external_id"], name="demo_access_grant_channel_external_uniq"
            ),
        ]

    def __str__(self) -> str:
        return f"demo_access_grant {self.id}"  # never the external id


class OwnerLink(models.Model):
    """The owner's Telegram chat for a tenant, and its pending invite. No RLS: the
    notify bot must find the tenant *from* the chat (like DemoSession, ADR-006/007)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    tenant = models.OneToOneField(Tenant, on_delete=models.CASCADE, related_name="+")
    chat_id = models.BigIntegerField(null=True, blank=True)  # NULL until linked
    linked_at = models.DateTimeField(null=True, blank=True)
    invite_hash = models.CharField(max_length=64, null=True, blank=True, unique=True)  # sha256 hex
    invite_expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "owner_link"
        indexes = [models.Index(fields=["chat_id"], name="owner_link_chat_idx")]

    def __str__(self) -> str:
        return f"owner_link {self.id}"  # never the chat id


class OwnerEvent(models.Model):
    """A message received by the notify bot, before it is known which tenant it
    belongs to (if any). No RLS, like DemoEvent."""

    class Status(models.TextChoices):
        PENDING = "pending"
        DONE = "done"
        FAILED = "failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    provider_event_id = models.CharField(max_length=200, unique=True)  # Telegram's update_id
    payload = models.JSONField()  # the item, as inbound_event.payload
    status = models.CharField(
        max_length=8, choices=Status, default=Status.PENDING, db_default=Status.PENDING
    )
    received_at = models.DateTimeField()

    class Meta:
        db_table = "owner_event"
        indexes = [models.Index(fields=["received_at"], name="owner_event_retention_idx")]

    def __str__(self) -> str:
        return f"owner_event {self.id}"


class OwnerChangeRequest(models.Model):
    """Petición de cambio acotado (aplicar o revertir) encolada por `worker-inbound`
    (`fp_app`) para que `worker-owner` (`fp_owner`) la aplique sobre `tenancy.store`
    (ADR-035). Sin RLS por diseño, como `owner_event` y `owner_bounded_change`; el
    trabajo de Procrastinate solo lleva su `id`."""

    class Kind(models.TextChoices):
        APPLY = "apply"
        REVERT = "revert"

    class Status(models.TextChoices):
        PENDING = "pending"
        DONE = "done"
        FAILED = "failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=8, choices=Kind)
    pack = models.CharField(max_length=32, blank=True, default="", db_default="")
    action = models.CharField(max_length=64, blank=True, default="", db_default="")
    target = models.CharField(max_length=64, blank=True, default="", db_default="")
    date = models.DateField(null=True, blank=True)
    reason = models.TextField(blank=True, default="", db_default="")
    special_id = models.CharField(max_length=64, blank=True, default="", db_default="")
    dataset = models.CharField(max_length=64, blank=True, default="", db_default="")
    path = models.CharField(max_length=200, blank=True, default="", db_default="")
    content = models.TextField(blank=True, default="", db_default="")
    bounded_change = models.ForeignKey(
        OwnerBoundedChange,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
    )
    status = models.CharField(
        max_length=8, choices=Status, default=Status.PENDING, db_default=Status.PENDING
    )
    error = models.TextField(blank=True, default="", db_default="")
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "owner_change_request"
        indexes = [
            models.Index(fields=["tenant", "created_at"], name="ocr_tenant_created_idx"),
            models.Index(
                fields=["tenant", "created_at"],
                condition=models.Q(status="pending"),
                name="ocr_pending_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        kind="apply",
                        date__isnull=False,
                    )
                    & ~models.Q(pack="")
                    & ~models.Q(action="")
                    & ~models.Q(special_id="")
                    & ~models.Q(dataset="")
                    & ~models.Q(path="")
                )
                | models.Q(kind="revert", bounded_change__isnull=False),
                name="ocr_kind_fields_chk",
            ),
        ]

    def __str__(self) -> str:
        return f"owner_change_request {self.id}"


class OwnerDialogState(models.Model):
    """Estado de un diálogo guiado abierto en el bot de dueños (CHG-7, ADR-035).
    Sin RLS por diseño, como `owner_link` y `owner_event`: se consulta por `chat_id`
    antes de resolver el negocio (`tenant` es nulo hasta que un chat multi-tenant elige
    negocio). Efímera: caduca en `expires_at`."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    chat_id = models.BigIntegerField(unique=True)
    tenant = models.ForeignKey(
        Tenant, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    pack = models.CharField(max_length=32)
    action_id = models.CharField(max_length=64)
    step = models.SmallIntegerField(default=0, db_default=0)
    collected = models.JSONField(default=dict, db_default={})
    expires_at = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "owner_dialog_state"
        indexes = [models.Index(fields=["expires_at"], name="owner_dialog_expires_idx")]

    def __str__(self) -> str:
        return f"owner_dialog_state {self.id}"  # nunca el chat_id ni collected


class PlatformCache(models.Model):
    """Django DatabaseCache's platform table (no customer data or tenant scope)."""

    cache_key = models.CharField(max_length=255, primary_key=True)
    value = models.TextField()
    expires = models.DateTimeField(db_index=True)

    class Meta:
        db_table = "platform_cache"

    def __str__(self) -> str:
        return self.cache_key
