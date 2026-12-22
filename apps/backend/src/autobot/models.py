"""Django loads the app's models from here; they live in their modules."""

from autobot.ops.models import AuditEvent, OpsAlert, SystemSample
from autobot.runtime.models import (
    Contact,
    Conversation,
    DemoEvent,
    DemoSession,
    InboundEvent,
    MetricEvent,
    Notification,
    OutboundMessage,
    OwnerChangeRequest,
    OwnerEvent,
    OwnerLink,
    PlatformCache,
)
from autobot.tenancy.models import ConfigFollower, Tenant

__all__ = [
    "AuditEvent",
    "ConfigFollower",
    "Contact",
    "Conversation",
    "DemoEvent",
    "DemoSession",
    "InboundEvent",
    "MetricEvent",
    "Notification",
    "OpsAlert",
    "OutboundMessage",
    "OwnerChangeRequest",
    "OwnerEvent",
    "OwnerLink",
    "PlatformCache",
    "SystemSample",
    "Tenant",
]
