import pytest

from core.phone import description_waid, event_belongs, phone_key


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("600 11 22 33", "34600112233"),
        ("+34 600 11 22 33", "34600112233"),
        ("34600112233", "34600112233"),
        ("0034600112233", "0034600112233"),  # not guessed: only 9 digits get the prefix
        ("+44 7700 900123", "447700900123"),
        ("", ""),
        (None, ""),
        ("sin número", ""),
    ],
)
def test_phone_key(value: str | None, expected: str) -> None:
    assert phone_key(value) == expected


def test_spanish_forms_of_one_number_compare_equal() -> None:
    assert phone_key("600112233") == phone_key("+34600112233") == phone_key("34 600-112-233")


EXTERNAL = "ES.ABC123"
PHONE = "600112233"


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        (f"WaId: {EXTERNAL}\nEstado: confirmada", True),
        (f"Nombre: Ana\nWaId: {EXTERNAL}", True),
        (f"Nombre: Ana<br>WaId: {EXTERNAL}<br>Estado: x", True),
        (f"<b>WaId:</b> {EXTERNAL}", True),
        (f"   waid :   {EXTERNAL}   ", True),
        (f"xwaid: {EXTERNAL}\nWaId: {EXTERNAL}", True),
        (f"Cliente WaId: {EXTERNAL}", False),  # in mid-line: it is not a WaId line
        (f"xwaid: {EXTERNAL}", False),
        (f"nota waid: ES.OTRO\nWaId: {EXTERNAL}", False),  # ambiguous: another one first
        ("WaId: ES.OTRO", False),
        (f"WaId: ES.OTRO\nTelefono: {PHONE}", True),  # the phone is still theirs
        ("Nombre: Ana", False),
        ("", False),
        (None, False),
        (f"Telefono: {PHONE}", True),
        ("Telefono: +34 600 11 22 33", True),
        ("Telefono: 34600112233", True),
        (f"<p>Telefono: {PHONE}</p>", True),
        ("Telefono: 611000000", False),
        ("Telefono: 12345", False),
    ],
)
def test_legacy_description_ownership(description: str | None, expected: bool) -> None:
    """Same verdict the Calendar client's listing and the salon pack gave in a chain."""
    assert event_belongs({}, description, "c1", PHONE, EXTERNAL) is expected


def test_description_waid_is_the_first_one_and_opens_its_line() -> None:
    assert description_waid(f"Nombre: Ana\nWaId: {EXTERNAL}") == EXTERNAL
    assert description_waid(f"Cliente WaId: {EXTERNAL}") is None


def test_fp_contact_mark_wins_over_the_description() -> None:
    legacy = f"WaId: {EXTERNAL}\nTelefono: {PHONE}"
    assert not event_belongs({"fp_contact": "other"}, legacy, "c1", PHONE, EXTERNAL)
    assert event_belongs({"fp_contact": "alias"}, "", "c1", None, None, ["alias"])
