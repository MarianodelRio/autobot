"""The statements of a simple message, from the webhook to the sent reply, have a
ceiling: an extra query per message is paid on every message of every business, so a
change that adds one has to say so here."""

from typing import Any

import httpx
import pytest
from django.db import connections
from django.test.utils import CaptureQueriesContext

from autobot.channels import adapters
from autobot.runtime import process
from autobot.runtime.models import OutboundMessage
from autobot.runtime.outbound import send_message
from autobot.tenancy.registry import get_registry
from tests.helpers.integration import events, post_wa, wa_tenant, wa_text

pytestmark = [
    pytest.mark.django_db(transaction=True, databases=["default", "owner"]),
    pytest.mark.usefixtures("clean_jobs"),
]

# Measured with the toy pack, an existing contact, one reply and the provider accepting it. The
# application's own statements, BEGIN/COMMIT and `set_config` included; raise it only
# on purpose.
MAX_STATEMENTS = 31


def test_a_simple_message_stays_within_its_statement_budget(
    tenants: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenants(wa_tenant())
    tenant = get_registry().by_slug["wa"]
    ok = httpx.Response(200, json={"messages": [{"id": "wamid.SENT"}]})
    client = httpx.Client(transport=httpx.MockTransport(lambda request: ok))
    monkeypatch.setattr(adapters.WHATSAPP, "client", client)

    # The first message creates the contact and the conversation: the budget is for the
    # next ones, which are almost all of them.
    assert post_wa(wa_text("hola")) == 200
    process.process_event(tenant.id, events()[-1].id, last_attempt=False)

    with CaptureQueriesContext(connections["default"]) as captured:
        assert post_wa(wa_text("hola")) == 200
        process.process_event(tenant.id, events()[-1].id, last_attempt=False)
        message = OutboundMessage.objects.using("owner").order_by("-created_at").first()
        assert message is not None
        send_message(tenant.id, message.id)
    sql = [q["sql"] for q in captured.captured_queries]
    assert OutboundMessage.objects.using("owner").get(id=message.id).status == "sent"
    assert len(sql) <= MAX_STATEMENTS, "\n".join(sql)
