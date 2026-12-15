"""Partial and expression indexes for the sweeps of `ops_check` and `reconcile_unknown`
(`runtime/sweeps.py`, `ops/cases.py`). Expand only: `AddIndex` and nothing else, so the
previous version keeps working (`outbound_pending_idx` stays). The tables already have RLS,
policies and grants; none of them changes."""

import django.db.models.functions.comparison
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("autobot", "0039_conversation_pending"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="inboundevent",
            index=models.Index(
                condition=models.Q(("status", "pending")),
                fields=["tenant", "received_at"],
                name="inbound_pending_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="notification",
            index=models.Index(
                models.F("tenant"),
                django.db.models.functions.comparison.Coalesce(
                    models.F("failed_at"), models.F("created_at")
                ),
                condition=models.Q(("status__in", ("failed", "expired"))),
                name="notification_lost_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="notification",
            index=models.Index(
                condition=models.Q(("status", "held")),
                fields=["tenant", "created_at"],
                name="notification_held_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="outboundmessage",
            index=models.Index(
                condition=models.Q(("status__in", ("pending", "sending"))),
                fields=["tenant", "created_at"],
                name="outbound_live_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="outboundmessage",
            index=models.Index(
                models.F("tenant"),
                django.db.models.functions.comparison.Coalesce(
                    models.F("failed_at"), models.F("created_at")
                ),
                condition=models.Q(("status", "failed")),
                name="outbound_failed_idx",
            ),
        ),
    ]
