"""Unit tests for LibrusApiClient.async_get_homework.

librus-apix `get_homework` returns Homework dataclasses whose dates are two
table cells glued with a space (e.g. "2026-10-02 piątek"). The fetcher maps
them to English-keyed dicts with an ISO `due_date` parsed tolerantly.
Only the list endpoint is used — `homework_detail` is never called.
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from librus_apix.exceptions import ParseError
from librus_apix.homework import Homework

from custom_components.librus_apix import LibrusApiClient


@pytest.fixture
def client():
    """A LibrusApiClient with auth pre-seeded (no real Librus call)."""
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._token = "fake"
    with patch.object(c, "_apply_headers"):
        yield c


def _hw(completion: str, przedmiot: str = "matematyka", task: str = "2026-09-20 pon.") -> Homework:
    """Homework tak jak buduje go librus-apix: pozycyjnie z komorek wiersza.

    Komorka 0 (Przedmiot) trafia do `lesson`, komorka 2 (Temat) do `subject`.
    """
    return Homework(
        lesson=przedmiot,
        teacher="Jan Kowalski",
        subject="Funkcje",
        category="Zadanie domowe",
        task_date=task,
        completion_date=completion,
        href="123456",
    )


async def test_maps_homework_and_sorts_by_due_date(hass, client):
    later = (date.today() + timedelta(days=5)).isoformat()
    sooner = (date.today() + timedelta(days=2)).isoformat()
    items = [_hw(f"{later} piątek", "polski"), _hw(f"{sooner} wtorek")]
    with patch(
        "custom_components.librus_apix.get_homework", return_value=items
    ) as mock_get:
        result = await client.async_get_homework(days_ahead=30)

    _, date_from, date_to = mock_get.call_args.args
    assert date_from == date.today().isoformat()
    assert date_to == (date.today() + timedelta(days=30)).isoformat()

    assert [h["subject"] for h in result] == ["matematyka", "polski"]
    first = result[0]
    assert first["due_date"] == sooner
    assert first["due_date_raw"] == f"{sooner} wtorek"
    assert first["days_until"] == 2
    assert first["task_date"] == "2026-09-20"
    assert first["teacher"] == "Jan Kowalski"
    assert first["subject"] == "matematyka"
    assert first["topic"] == "Funkcje"
    assert "lesson" not in first
    assert first["category"] == "Zadanie domowe"
    assert first["href"] == "123456"


async def test_polish_date_format_is_parsed(hass, client):
    due = date.today() + timedelta(days=3)
    with patch(
        "custom_components.librus_apix.get_homework",
        return_value=[_hw(due.strftime("%d.%m.%Y"))],
    ):
        result = await client.async_get_homework()
    assert result[0]["due_date"] == due.isoformat()


async def test_unparseable_date_goes_last_with_none(hass, client):
    due = (date.today() + timedelta(days=1)).isoformat()
    with patch(
        "custom_components.librus_apix.get_homework",
        return_value=[_hw("brak terminu"), _hw(due)],
    ):
        result = await client.async_get_homework()
    assert result[0]["due_date"] == due
    assert result[1]["due_date"] is None
    assert result[1]["days_until"] is None


async def test_parse_error_returns_none(hass, client):
    """ParseError: None bez re-logowania i bez ponowienia (cache zostaje)."""
    with patch(
        "custom_components.librus_apix.get_homework",
        side_effect=ParseError("layout changed"),
    ) as mock_get, patch.object(
        client, "async_authenticate", AsyncMock()
    ) as auth:
        assert await client.async_get_homework() is None
    assert mock_get.call_count == 1
    auth.assert_not_called()


# ---------------------------------------------------------------------------
# Kolejnosc kolumn: test przez prawdziwy parser biblioteki, nie konstruktor
# ---------------------------------------------------------------------------


def _row(przedmiot, nauczyciel, temat, kategoria, zadano, termin, nr="123456"):
    """Wiersz tabeli `myHomeworkTable` w kolejnosci kolumn czytanej przez librus-apix:
    Przedmiot, Nauczyciel, Temat, Kategoria, Data zadania (+dzien), Termin (+dzien)."""
    return (
        '<tr class="line0">'
        f"<td>{przedmiot}</td><td>{nauczyciel}</td><td>{temat}</td><td>{kategoria}</td>"
        f"<td>{zadano}</td><td>pon.</td><td>{termin}</td><td>piątek</td>"
        f"<td><input type=\"button\" onclick=\"location.href='/moje_zadania/podglad/{nr}'\"></td>"
        "</tr>"
    )


async def test_columns_through_the_real_library_parser(hass, client):
    due = (date.today() + timedelta(days=4)).isoformat()
    html = (
        '<html><body><table class="decorated myHomeworkTable">'
        + _row("Matematyka", "Jan Kowalski", "Funkcje liniowe", "Zadanie domowe", "2026-09-20", due)
        + "</table></body></html>"
    )
    client._client.post.return_value.text = html
    client._client.HOMEWORK_URL = "https://synergia.librus.pl/moje_zadania"

    (hw,) = await client.async_get_homework()

    assert hw["subject"] == "Matematyka"      # komorka 0 = Przedmiot
    assert hw["topic"] == "Funkcje liniowe"   # komorka 2 = Temat
    assert hw["teacher"] == "Jan Kowalski"
    assert hw["category"] == "Zadanie domowe"
    assert hw["due_date"] == due
    assert hw["href"] == "123456"
    assert "lesson" not in hw
