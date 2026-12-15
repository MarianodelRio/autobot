"""`pending_event_id` and `pending_until` on `conversation` (ADR-033): an operation a pack
asked to continue later (a booking Google did not confirm in time). Expand only: two
nullable columns and a partial index on a table that already has RLS; the policies and
grants cover the table, so neither changes."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("autobot", "0038_failed_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="conversation",
            name="pending_event_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="conversation",
            name="pending_until",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name="conversation",
            index=models.Index(
                condition=models.Q(("pending_until__isnull", False)),
                fields=["pending_until"],
                name="conversation_pending_idx",
            ),
        ),
    ]
