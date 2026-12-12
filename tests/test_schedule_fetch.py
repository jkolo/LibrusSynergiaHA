"""Unit tests for LibrusApiClient.async_get_schedule_events enrichment.

librus-apix parses the Librus tooltip into `Event.data` (e.g. `Nauczyciel`,
`Opis`); missing values come back as the literal string "unknown". The
fetcher exposes them as `teacher` / `description` / `details`, plus a Polish
`weekday` name, so dashboards can show what the exam is about.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from librus_apix.schedule import Event

from custom_components.librus_apix import LibrusApiClient

_WEEKDAYS = (
    "poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela",
)


@pytest.fixture
def client():
    """A LibrusApiClient with auth pre-seeded (no real Librus call)."""
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._token = "fake"
    with patch.object(c, "_apply_headers"):
        yield c


def _event(data: dict, title: str = "Sprawdzian") -> Event:
    today = date.today()
    return Event(
        title=title,
        subject="matematyka",
        data=data,
        day=str(today.day),
        number=3,
        hour="unknown",
        href="terminarz/szczegoly/123",
    )


async def _fetch(client, event: Event) -> list[dict]:
    schedule = defaultdict(list)
    schedule[date.today().day].append(event)
    with patch(
        "custom_components.librus_apix._fetch_schedule_month", return_value=(schedule, False)
    ):
        return await client.async_get_schedule_events(
            months_ahead=1, only_exams=False
        )


async def test_exposes_description_teacher_and_weekday(hass, client):
    result = await _fetch(
        client,
        _event({"Nauczyciel": "Jan Kowalski", "Opis": "Funkcje liniowe"}),
    )

    assert len(result) == 1
    ev = result[0]
    assert ev["description"] == "Funkcje liniowe"
    assert ev["teacher"] == "Jan Kowalski"
    assert ev["weekday"] == _WEEKDAYS[date.today().weekday()]
    # Opis jest tylko w `description`, nie dwa razy.
    assert ev["details"] == {"Nauczyciel": "Jan Kowalski"}


async def test_unknown_placeholders_become_empty(hass, client):
    result = await _fetch(
        client,
        _event({"Nauczyciel": "unknown", "Opis": "unknown", "Data dodania": "2026-10-19"}),
    )

    ev = result[0]
    assert ev["description"] == ""
    assert ev["teacher"] == ""
    assert ev["details"] == {"Data dodania": "2026-10-19"}


# ---------------------------------------------------------------------------
# Klasyfikacja event_type (dane z produkcji, 2026-09-25)
# ---------------------------------------------------------------------------


def _raw_event(subject: str, title: str, href: str = "terminarz/szczegoly/1") -> Event:
    return Event(
        title=title, subject=subject, data={}, day=str(date.today().day),
        number="unknown", hour="unknown", href=href,
    )


async def test_kartkowka_with_polish_o_is_quiz(hass, client):
    """Librus pisze „Kartkówka” (ó) — heurystyka szukała tylko „kartkow”."""
    result = await _fetch(client, _raw_event("język angielski", "Kartkówka"))
    assert result[0]["event_type"] == "quiz"
    assert result[0]["is_exam"] is True


async def test_teacher_absence_is_not_day_off(hass, client):
    """Nieobecność nauczyciela to nie dzień wolny ucznia (is_school_day)."""
    result = await _fetch(
        client,
        _raw_event(
            "Nieobecność:", "Nauczyciel: wakat matematyka",
            href="terminarz/szczegoly_wolne/123",
        ),
    )
    ev = result[0]
    assert ev["event_type"] == "teacher_absence"
    assert ev["is_day_off"] is False
    assert ev["is_exam"] is False


async def test_school_day_off_still_detected(hass, client):
    result = await _fetch(
        client,
        _raw_event(
            "Dzień Edukacji Narodowej - wolny od zajęć dydaktycznych: SP 110",
            "Dzień Edukacji Narodowej - wolny od zajęć dydaktycznych: SP 110",
            href="terminarz/szczegoly_wolne/55",
        ),
    )
    assert result[0]["event_type"] == "day_off"
    assert result[0]["is_day_off"] is True


# ---------------------------------------------------------------------------
# Lektury: Librus nie ma dla nich kategorii — wpis „Inne.” z opisem
# „Lektury - Katarynka, Janko Muzykant.” (dane z produkcji, 2026-10-13)
# ---------------------------------------------------------------------------


async def test_reading_detected_from_description(hass, client):
    event = _raw_event("język polski", "Inne.")
    event.data = {"Opis": "Lektury - Katarynka, Janko Muzykant."}
    result = await _fetch(client, event)
    ev = result[0]
    assert ev["event_type"] == "reading"
    assert ev["is_exam"] is False
    assert ev["is_day_off"] is False


async def test_reading_detected_from_title(hass, client):
    result = await _fetch(
        client, _raw_event("język polski", "Lektura: W pustyni i w puszczy")
    )
    assert result[0]["event_type"] == "reading"


async def test_exam_about_a_reading_stays_exam(hass, client):
    """„Sprawdzian z lektury” to nadal sprawdzian (liczy się do exams_in_*)."""
    event = _raw_event("język polski", "Sprawdzian")
    event.data = {"Opis": "Sprawdzian ze znajomości lektury „Katarynka”"}
    result = await _fetch(client, event)
    assert result[0]["event_type"] == "exam"
    assert result[0]["is_exam"] is True


# ---------------------------------------------------------------------------
# Nowe typy (wlasna klasyfikacja: schedule_types.classify_event)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "title", "event_type", "is_exam"),
    [
        ("Biologia", "Kartkówka odwołana", "cancelled", False),
        ("Wychowanie fizyczne", "Lekcja odwołana", "cancelled", False),
        ("Fizyka", "Klasówka", "class_test", True),
        ("", "Wycieczka klasowa do muzeum", "trip", False),
        ("", "Zebranie z rodzicami", "parent_meeting", False),
        ("Historia", "Przesunięcie z Nowak Jan na lekcji nr: 7 (Historia)", "lesson_shift", False),
    ],
)
async def test_new_event_types(hass, client, subject, title, event_type, is_exam):
    result = await _fetch(client, _raw_event(subject, title))
    assert result[0]["event_type"] == event_type
    assert result[0]["is_exam"] is is_exam
    assert result[0]["is_day_off"] is False


async def test_only_exams_drops_cancelled_quiz(hass, client):
    schedule = defaultdict(list)
    schedule[date.today().day].append(_raw_event("Biologia", "Kartkówka odwołana"))
    with patch(
        "custom_components.librus_apix._fetch_schedule_month", return_value=(schedule, False)
    ):
        result = await client.async_get_schedule_events(months_ahead=1, only_exams=True)
    assert result == []


async def test_day_off_keywords_from_the_plan(hass, client):
    for title in ("Ferie zimowe", "Dzień dyrektorski", "Przerwa świąteczna"):
        result = await _fetch(client, _raw_event("", title))
        assert result[0]["event_type"] == "day_off", title
        assert result[0]["is_day_off"] is True


async def test_teacher_name_is_not_classified(hass, client):
    """Nazwisko "Test" w tooltipie (Nauczyciel) nie robi z wpisu testu."""
    event = _raw_event("Fizyka", "Lekcja")
    event.data = {"Nauczyciel": "Jan Test"}
    result = await _fetch(client, event)
    assert result[0]["event_type"] == "other"
    assert result[0]["teacher"] == "Jan Test"
