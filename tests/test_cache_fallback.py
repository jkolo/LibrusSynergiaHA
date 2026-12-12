"""Nieudane pobranie sekcji zostawia jej poprzednie dane (takze czesciowo)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from librus_apix.schedule import Event
from librus_apix.timetable import Period

from custom_components.librus_apix import LibrusApiClient
from custom_components.librus_apix.coordinator import LibrusDataUpdateCoordinator

from .test_coordinator import fake_client  # noqa: F401  (fixture)

SECTIONS = {
    "async_get_schedule_events": ("schedule", [{"date": "2099-01-01", "title": "S", "subject": "m", "is_exam": True}]),
    "async_get_timetable_events": ("timetable", [{"date": "2099-01-01", "subject": "m", "lesson_number": 1, "day_off": False}]),
    "async_get_attendance": ("attendance", [{"date": "2099-01-01", "symbol": "ob"}]),
    "async_get_announcements": ("announcements", [{"date": "2099-01-01", "title": "A"}]),
}


@pytest.mark.parametrize("method", list(SECTIONS))
async def test_failed_section_keeps_previous_data_when_grades_ok(hass, fake_client, method):
    key, payload = SECTIONS[method]
    setattr(fake_client, method, AsyncMock(return_value=payload))
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    assert coordinator.data[key] == payload

    setattr(fake_client, method, AsyncMock(return_value=None))
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.data[key] == payload


async def test_failed_schedule_keeps_previous_upcoming_exams(hass, fake_client):
    exams = [{"date": "2099-01-01", "title": "S", "subject": "m", "is_exam": True}]
    fake_client.async_get_schedule_events = AsyncMock(return_value=exams)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    assert coordinator.data["upcoming_exams"] == exams

    fake_client.async_get_schedule_events = AsyncMock(return_value=None)
    await coordinator.async_refresh()

    assert coordinator.data["upcoming_exams"] == exams


async def test_empty_list_is_a_valid_result(hass, fake_client):
    """[] (np. brak ogloszen) to poprawny wynik, nie awaria."""
    fake_client.async_get_announcements = AsyncMock(return_value=[{"date": "d", "title": "A"}])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()

    fake_client.async_get_announcements = AsyncMock(return_value=[])
    await coordinator.async_refresh()

    assert coordinator.data["announcements"] == []


async def test_coordinator_passes_previous_lists_to_fetchers(hass, fake_client):
    prev_schedule = [{"date": "2099-01-01", "title": "S", "subject": "m", "is_exam": True}]
    # `day_off` to pole pochodne (koordynator ustawia je w kazdym cyklu).
    prev_timetable = [{"date": "2099-01-01", "subject": "m", "day_off": False}]
    fake_client.async_get_schedule_events = AsyncMock(return_value=prev_schedule)
    fake_client.async_get_timetable_events = AsyncMock(return_value=prev_timetable)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await coordinator.async_refresh()

    assert fake_client.async_get_schedule_events.call_args.kwargs["previous"] == prev_schedule
    assert fake_client.async_get_timetable_events.call_args.kwargs["previous"] == prev_timetable


# ---------------------------------------------------------------------------
# Czesciowe slice'y: miesiace terminarza i tygodnie planu
# ---------------------------------------------------------------------------


@pytest.fixture
def client():
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._token = "fake"
    with patch.object(c, "_apply_headers"), patch("custom_components.librus_apix.time.sleep"):
        yield c


def _next_month_first() -> date:
    return (date.today().replace(day=1) + timedelta(days=32)).replace(day=1)


async def test_schedule_failed_month_filled_from_previous(hass, client):
    today = date.today()
    nxt = _next_month_first()
    cached_next = {
        "title": "Sprawdzian", "subject": "m", "date": (nxt + timedelta(days=3)).isoformat(),
        "is_exam": True, "days_until": 1, "event_type": "exam",
    }
    cached_this_month_old = {
        "title": "Stare", "subject": "m", "date": today.isoformat(), "is_exam": False,
        "days_until": 0, "event_type": "other",
    }
    event = Event(
        title="Kartkowka", subject="m", data={}, day=str(today.day),
        number=1, hour="unknown", href="terminarz/szczegoly/1",
    )
    schedule = defaultdict(list)
    schedule[today.day].append(event)

    def _get_schedule(_client, month, year):
        if int(month) == nxt.month:
            raise RuntimeError("503")
        return schedule, False

    with patch("custom_components.librus_apix._fetch_schedule_month", side_effect=_get_schedule):
        result = await client.async_get_schedule_events(
            months_ahead=2, only_exams=False, previous=[cached_next, cached_this_month_old]
        )

    titles = {e["title"] for e in result}
    assert "Kartkowka" in titles                # swiezy miesiac
    assert "Sprawdzian" in titles               # z cache dla nieudanego miesiaca
    assert "Stare" not in titles                # cache tylko dla nieudanych zakresow
    kept = next(e for e in result if e["title"] == "Sprawdzian")
    assert kept["date"] == (nxt + timedelta(days=3)).isoformat()


async def test_schedule_keeps_past_days_of_current_month(hass, client):
    from custom_components.librus_apix.time_utils import today as ha_today
    today = ha_today()
    event = Event(
        title="Wczoraj", subject="m", data={}, day="1", number=1, hour="unknown",
        href="terminarz/szczegoly/9",
    )
    schedule = defaultdict(list)
    schedule[1].append(event)
    with patch("custom_components.librus_apix._fetch_schedule_month", return_value=(schedule, False)):
        result = await client.async_get_schedule_events(months_ahead=1, only_exams=False)
    assert [e["date"] for e in result] == [today.replace(day=1).isoformat()]


async def test_schedule_all_months_failed_returns_none(hass, client):
    with patch("custom_components.librus_apix._fetch_schedule_month", side_effect=RuntimeError("503")):
        assert await client.async_get_schedule_events(
            months_ahead=2, only_exams=False, previous=[{"date": "2099-01-01"}]
        ) is None


async def test_schedule_previous_respects_only_exams(hass, client):
    nxt = _next_month_first()
    prev = [
        {"title": "E", "date": nxt.isoformat(), "is_exam": True, "days_until": 1},
        {"title": "O", "date": nxt.isoformat(), "is_exam": False, "days_until": 1},
    ]

    def _get_schedule(_client, month, year):
        if int(month) == nxt.month:
            raise RuntimeError("503")
        return defaultdict(list), False

    with patch("custom_components.librus_apix._fetch_schedule_month", side_effect=_get_schedule):
        result = await client.async_get_schedule_events(
            months_ahead=2, only_exams=True, previous=prev
        )

    assert [e["title"] for e in result] == ["E"]


def _period(day: date, subject: str) -> Period:
    return Period(
        subject=subject, teacher_and_classroom="", date=day.isoformat(),
        date_from="08:00", date_to="08:45", weekday="x", number=1, info={},
        next_recess_from=None, next_recess_to=None,
    )


async def test_timetable_failed_week_filled_from_previous(hass, client):
    monday = date.today() - timedelta(days=date.today().weekday())
    next_monday = monday + timedelta(weeks=1)
    prev = [
        {"subject": "Stary", "date": monday.isoformat(), "time_from": "08:00"},
        {"subject": "Z cache", "date": (next_monday + timedelta(days=1)).isoformat(),
         "time_from": "09:00"},
    ]

    def _get_timetable(_client, monday_dt):
        if monday_dt.date() == next_monday:
            raise RuntimeError("503")
        return [[_period(monday, "Swiezy")]], False

    with patch("custom_components.librus_apix._fetch_timetable_week", side_effect=_get_timetable):
        result = await client.async_get_timetable_events(weeks_ahead=2, previous=prev)

    assert [l["subject"] for l in result] == ["Swiezy", "Z cache"]


async def test_timetable_all_weeks_failed_returns_none(hass, client):
    with patch("custom_components.librus_apix._fetch_timetable_week", side_effect=RuntimeError("503")):
        assert await client.async_get_timetable_events(
            weeks_ahead=2, previous=[{"date": "2099-01-01"}]
        ) is None
