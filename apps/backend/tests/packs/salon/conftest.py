import pytest

from core.testing.harness import ChannelType, Conversation
from packs.salon import booking
from packs.salon.pack import pack
from packs.salon.testing import FakeCalendar
from tests.packs.salon.test_config import configuration


@pytest.fixture(autouse=True)
def reset_availability_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """La caché de disponibilidad en memoria empieza vacía en cada test."""
    monkeypatch.setattr(
        booking, "availability_cache", booking.TTLCache(ttl=booking.AVAILABILITY_CACHE_TTL)
    )


@pytest.fixture(params=["whatsapp", "telegram"])
def salon(request: pytest.FixtureRequest) -> Conversation:
    channel: ChannelType = request.param
    return Conversation(
        pack,
        config=configuration(),
        channel=channel,
        calendar=FakeCalendar(),
        now="2026-03-24T09:00:00+01:00",
    )
