"""Dni wolne z terminarza oznaczone w planie lekcji (`day_off`)."""

from __future__ import annotations

from custom_components.librus_apix.coordinator import _mark_days_off
from custom_components.librus_apix.time_utils import today as _today

from .test_coordinator import fake_client  # noqa: F401  (fixture)


def _lesson(date, nr=1):
    return {"date": date, "lesson_number": nr, "subject": "m", "info": {}}


def test_marks_lessons_on_days_off_and_flags_the_rest_false():
    timetable = [_lesson("2026-12-23"), _lesson("2026-12-23", 2), _lesson("2026-12-24")]
    schedule = [{"date": "2026-12-23", "is_day_off": True, "event_type": "day_off"}]
    result = _mark_days_off(timetable, schedule)
    assert [l["day_off"] for l in result] == [True, True, False]
    assert "day_off" not in timetable[0]  # kopie, nie mutacja


def test_teacher_absence_is_not_a_day_off():
    schedule = [{"date": "2026-12-23", "is_day_off": True, "event_type": "teacher_absence"}]
    assert _mark_days_off([_lesson("2026-12-23")], schedule)[0]["day_off"] is False
    schedule = [{"date": "2026-12-23", "is_day_off": False, "event_type": "day_off"}]
    assert _mark_days_off([_lesson("2026-12-23")], schedule)[0]["day_off"] is False


def test_stale_cached_flag_does_not_survive_a_removed_day_off():
    timetable = [{**_lesson("2026-12-23"), "day_off": True}]
    assert _mark_days_off(timetable, [])[0]["day_off"] is False


def test_past_day_off_dates_are_kept_when_the_schedule_dropped_them():
    timetable = [_lesson("2026-12-21"), _lesson("2026-12-22")]
    result = _mark_days_off(timetable, [], past_days_off={"2026-12-21"})
    assert [l["day_off"] for l in result] == [True, False]


def test_past_days_off_come_from_the_previous_timetable():
    from datetime import date, timedelta

    from custom_components.librus_apix.coordinator import _past_days_off

    today = _today()
    iso = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731
    previous = [
        {"date": iso(-2), "day_off": True},   # miniony dzien wolny
        {"date": iso(-1), "day_off": False},
        {"date": iso(0), "day_off": True},    # dzis - schedule go jeszcze ma
        {"date": iso(1), "day_off": True},
    ]
    assert _past_days_off(previous) == {iso(-2)}
    assert _past_days_off(None) == set()


async def test_coordinator_keeps_this_weeks_past_day_off(hass, fake_client):
    from datetime import date, timedelta
    from unittest.mock import AsyncMock

    from custom_components.librus_apix.coordinator import LibrusDataUpdateCoordinator

    past = (_today() - timedelta(days=1)).isoformat()
    future = (_today() + timedelta(days=1)).isoformat()
    day_off = {"date": past, "title": "Ferie", "subject": "", "is_day_off": True,
               "is_exam": False, "event_type": "day_off"}
    fake_client.async_get_schedule_events = AsyncMock(return_value=[day_off])
    fake_client.async_get_timetable_events = AsyncMock(return_value=[
        {"date": past, "lesson_number": 1}, {"date": future, "lesson_number": 1},
    ])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    assert [l["day_off"] for l in coordinator.data["timetable"]] == [True, False]

    # Fetcher terminarza pomija przeszle wpisy: dzien wolny zostaje z poprzedniego planu.
    fake_client.async_get_schedule_events = AsyncMock(return_value=[])
    await coordinator.async_refresh()
    assert [l["day_off"] for l in coordinator.data["timetable"]] == [True, False]
