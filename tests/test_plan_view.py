"""Widoki planu lekcji: plan dzis/jutro i nastepna lekcja (czyste funkcje)."""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from homeassistant.util import dt as dt_util

from custom_components.librus_apix.plan_view import (
    next_boundary,
    next_lesson_view,
    plan_day_view,
)


@pytest.fixture(autouse=True)
def _warsaw():
    previous = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Warsaw"))
    yield
    dt_util.set_default_time_zone(previous)


def _at(iso: str) -> datetime:
    return datetime.fromisoformat(iso).replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)


def _lesson(day, n, start, end, subject="Matematyka", **extra):
    return {
        "date": day, "lesson_number": n, "time_from": start, "time_to": end,
        "subject": subject, "teacher_and_classroom": "Nowak Jan s. 12",
        "info": {}, "struck": False, "day_off": False, **extra,
    }


# 2026-10-02 piatek, 2026-10-05 poniedzialek, 2026-10-06 wtorek.
TT = [
    _lesson("2026-10-02", 1, "08:00", "08:45", "Polski"),
    _lesson("2026-10-02", 2, "08:55", "09:40", "Matematyka"),
    _lesson("2026-10-05", 1, "08:00", "08:45", "Historia"),
    _lesson("2026-10-06", 1, "09:00", "09:45", "Fizyka"),
]


def test_friday_after_last_lesson_today_is_monday_tomorrow_tuesday():
    now = _at("2026-10-02T15:00:00")
    today = plan_day_view(TT, now, offset=0)
    tomorrow = plan_day_view(TT, now, offset=1)
    assert today["date"] == "2026-10-05" and today["state"] == 1
    assert tomorrow["date"] == "2026-10-06"


def test_friday_morning_today_is_friday_tomorrow_monday():
    now = _at("2026-10-02T07:00:00")
    today = plan_day_view(TT, now, offset=0)
    assert today["date"] == "2026-10-02" and today["state"] == 2
    assert plan_day_view(TT, now, offset=1)["date"] == "2026-10-05"


def test_lesson_attributes():
    tt = [_lesson("2026-10-02", 1, "08:00", "08:45", topic="T" * 300)]
    view = plan_day_view(tt, _at("2026-10-02T07:00:00"), offset=0)
    lesson = view["lessons"][0]
    assert lesson["number"] == 1
    assert lesson["time_from"] == "08:00" and lesson["time_to"] == "08:45"
    assert lesson["subject"] == "Matematyka"
    assert lesson["room"] == "12"
    assert lesson["tag"] is None
    assert len(lesson["topic"]) <= 100


def test_cancelled_not_counted_but_listed_with_tag():
    tt = [
        _lesson("2026-10-02", 1, "08:00", "08:45", struck=True),
        _lesson("2026-10-02", 2, "08:55", "09:40", info={"Odwołane": "x"}),
        _lesson("2026-10-02", 3, "09:50", "10:35"),
    ]
    view = plan_day_view(tt, _at("2026-10-02T07:00:00"), offset=0)
    assert view["state"] == 1
    assert [l["tag"] for l in view["lessons"]] == ["ODWOLANE", "ODWOLANE", None]


def test_day_off_day_is_skipped():
    tt = [
        _lesson("2026-10-05", 1, "08:00", "08:45", day_off=True),
        _lesson("2026-10-06", 1, "09:00", "09:45"),
    ]
    now = _at("2026-10-02T07:00:00")
    assert plan_day_view(tt, now, offset=0)["date"] == "2026-10-06"
    assert plan_day_view(tt, now, offset=1)["state"] is None


def test_no_data_state_none():
    view = plan_day_view([], _at("2026-10-02T07:00:00"), offset=0)
    assert view["state"] is None and view["date"] is None
    assert view["lessons"] == []


def test_plan_attributes_size():
    tt = [
        _lesson("2026-10-02", n, f"{7 + n:02d}:00", f"{7 + n:02d}:45",
                subject="P" * 80, topic="T" * 500, info={"Zastępstwo": "x" * 400})
        for n in range(1, 13)
    ]
    view = plan_day_view(tt, _at("2026-10-02T06:00:00"), offset=0)
    assert len(json.dumps(view, ensure_ascii=False).encode()) < 16384


def test_next_lesson_in_progress():
    view = next_lesson_view(TT, _at("2026-10-02T08:10:00"))
    assert view["state"] == "Polski"
    assert view["in_progress"] is True
    assert view["starts_at"] == "2026-10-02T08:00:00+02:00"
    assert view["ends_at"] == "2026-10-02T08:45:00+02:00"
    assert view["room"] == "12" and view["lesson_number"] == 1
    assert view["date"] == "2026-10-02" and view["tag"] is None


def test_next_lesson_switches_on_end_boundary():
    assert next_lesson_view(TT, _at("2026-10-02T08:44:59"))["state"] == "Polski"
    view = next_lesson_view(TT, _at("2026-10-02T08:45:00"))
    assert view["state"] == "Matematyka" and view["in_progress"] is False


def test_next_lesson_after_last_goes_to_next_day():
    view = next_lesson_view(TT, _at("2026-10-02T15:00:00"))
    assert view["state"] == "Historia" and view["date"] == "2026-10-05"


def test_next_lesson_skips_struck_and_day_off():
    tt = [
        _lesson("2026-10-02", 1, "08:00", "08:45", "A", struck=True),
        _lesson("2026-10-02", 2, "08:55", "09:40", "B", day_off=True),
        _lesson("2026-10-02", 3, "09:50", "10:35", "C"),
    ]
    assert next_lesson_view(tt, _at("2026-10-02T07:00:00"))["state"] == "C"


def test_next_lesson_none_when_nothing_upcoming():
    view = next_lesson_view(TT, _at("2026-10-07T07:00:00"))
    assert view["state"] is None and view["starts_at"] is None


def test_next_lesson_tag_substitution():
    tt = [_lesson("2026-10-02", 1, "08:00", "08:45", info={"Zastępstwo": "x"})]
    assert next_lesson_view(tt, _at("2026-10-02T07:00:00"))["tag"] == "ZASTEPSTWO"


def test_next_boundary():
    assert next_boundary(TT, _at("2026-10-02T07:00:00")) == _at("2026-10-02T08:00:00")
    assert next_boundary(TT, _at("2026-10-02T08:00:00")) == _at("2026-10-02T08:45:00")
    assert next_boundary(TT, _at("2026-10-07T07:00:00")) is None


def test_bad_times_ignored():
    tt = [_lesson("2026-10-02", 1, "", ""), _lesson("2026-10-02", 2, "x", "y")]
    assert next_lesson_view(tt, _at("2026-10-02T07:00:00"))["state"] is None


@pytest.mark.parametrize(
    ("text", "room"),
    [
        ("Nowak Jan s. 12", "12"),
        ("Jan Salamon s. 12", "12"),
        ("Ewa Salach", None),
        ("S. Nowak s. 12", "12"),
        ("S. Nowak", None),
        ("Anna Nowak s. sala gimnastyczna", "gimnastyczna"),
        ("Jan Kowalski s31", "31"),
        ("Jan Kowalski sala 5", "5"),
        ("Nowak Jan s. 12 / Kowalski Piotr s. 14", "12 / 14"),
        ("Nowak Jan s. 12 / Kowalski Piotr", "12"),
        ("Nowak Jan s. 12 / Kowalski Piotr s. 12", "12"),
        ("", None),
    ],
)
def test_room_extraction(text, room):
    tt = [_lesson("2026-10-02", 1, "08:00", "08:45", teacher_and_classroom=text)]
    view = next_lesson_view(tt, _at("2026-10-02T07:00:00"))
    assert view["room"] == room


def test_winter_time_offset():
    tt = [_lesson("2026-12-02", 1, "08:00", "08:45")]
    view = next_lesson_view(tt, _at("2026-12-02T07:00:00"))
    assert view["starts_at"] == "2026-12-02T08:00:00+01:00"


def test_polish_wall_clock_with_utc_ha_timezone():
    dt_util.set_default_time_zone(dt_util.get_time_zone("UTC"))
    tt = [_lesson("2026-10-02", 1, "08:00", "08:45")]
    now = datetime.fromisoformat("2026-10-02T05:00:00+00:00")
    view = next_lesson_view(tt, now)
    # 08:00 w Warszawie (CEST) = 06:00 UTC.
    assert view["starts_at"] == "2026-10-02T06:00:00+00:00"
    assert next_boundary(tt, now) == datetime.fromisoformat("2026-10-02T06:00:00+00:00")


def test_days_ahead():
    now = _at("2026-10-02T07:00:00")
    assert plan_day_view(TT, now, offset=0)["days_ahead"] == 0
    assert plan_day_view(TT, now, offset=1)["days_ahead"] == 3
    after = _at("2026-10-02T15:00:00")
    assert plan_day_view(TT, after, offset=0)["days_ahead"] == 3
    assert next_lesson_view(TT, now)["days_ahead"] == 0
    assert next_lesson_view(TT, after)["days_ahead"] == 3
    assert plan_day_view([], now, offset=0)["days_ahead"] is None
    assert next_lesson_view([], now)["days_ahead"] is None


def test_unparseable_times_listed_but_not_counted():
    tt = [
        _lesson("2026-10-02", 1, "", "", "Bez godzin"),
        _lesson("2026-10-02", 2, "08:55", "09:40", "Matematyka"),
    ]
    view = plan_day_view(tt, _at("2026-10-02T07:00:00"), offset=0)
    assert view["state"] == 1
    assert [l["subject"] for l in view["lessons"]] == ["Matematyka", "Bez godzin"]
    assert view["lessons"][1]["time_from"] in (None, "")
    # Dzien tylko z lekcjami bez godzin nie jest dniem z lekcjami.
    only = [_lesson("2026-10-02", 1, "", "")]
    assert plan_day_view(only, _at("2026-10-02T07:00:00"), offset=0)["state"] is None


# ---------------------------------------------------------------------------
# Encje (start z cache, bez odswiezenia) i timer na granicy lekcji
# ---------------------------------------------------------------------------

from unittest.mock import AsyncMock, MagicMock, patch  # noqa: E402

from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402

from custom_components.librus_apix._data_store import LibrusCache  # noqa: E402
from custom_components.librus_apix.const import DOMAIN  # noqa: E402

TRACK = "custom_components.librus_apix.sensor.async_track_point_in_time"


class _Timers:
    """Podmiana `async_track_point_in_time`: zapisuje punkty i callbacki."""

    def __init__(self):
        self.calls = []  # (point, callback, unsub)

    def __call__(self, hass, action, point):
        unsub = MagicMock()
        self.calls.append((point, action, unsub))
        return unsub


async def _setup(hass, entry, set_now, now_iso, timers, timetable=TT):
    set_now(now_iso)
    cached = {
        "student_info": None, "grades": [], "messages": [], "grades_by_subject": {},
        "upcoming_exams": [], "schedule": [], "timetable": timetable,
        "attendance": [], "attendance_frequency": {}, "attendance_by_subject": {},
        "announcements": [], "current_semester": 1,
    }
    with patch(TRACK, timers), patch(
        "custom_components.librus_apix.LibrusDataStore", autospec=True
    ) as store_cls, patch(
        "custom_components.librus_apix.coordinator.LibrusDataUpdateCoordinator._scheduled_refresh",
        new=AsyncMock(),
    ):
        store_cls.return_value.async_load = AsyncMock(return_value=LibrusCache(
            data=cached, saved_at=dt_util.utcnow(),
            seeded=frozenset(), version_changed=False,
        ))
        store_cls.return_value.async_save = AsyncMock()
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    registry = er.async_get(hass)

    def state(key):
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{key}"
        )
        assert entity_id, key
        return hass.states.get(entity_id)

    return state


async def test_entities_from_cache_start_arm_boundary(
    hass: HomeAssistant, mock_config_entry, mock_librus_client, set_now
):
    timers = _Timers()
    state = await _setup(
        hass, mock_config_entry, set_now, "2026-10-02T08:10:00", timers
    )
    assert state("plan_dzis").state == "2"
    assert state("plan_dzis").attributes["date"] == "2026-10-02"
    assert state("plan_dzis").attributes["days_ahead"] == 0
    assert len(state("plan_dzis").attributes["lessons"]) == 2
    assert state("plan_jutro").attributes["date"] == "2026-10-05"
    nxt = state("nastepna_lekcja")
    assert nxt.state == "Polski" and nxt.attributes["in_progress"] is True
    # 3 sensory, kazdy uzbrojony na koniec trwajacej lekcji, bez petli.
    assert len(timers.calls) == 3
    assert {c[0] for c in timers.calls} == {_at("2026-10-02T08:45:00")}


async def test_timer_callback_switches_state_and_rearms(
    hass: HomeAssistant, mock_config_entry, mock_librus_client, set_now
):
    timers = _Timers()
    state = await _setup(
        hass, mock_config_entry, set_now, "2026-10-02T08:10:00", timers
    )
    armed = list(timers.calls)
    set_now("2026-10-02T08:45:00")
    with patch(TRACK, timers):
        for point, callback_, _ in armed:
            callback_(point)
        await hass.async_block_till_done()
    nxt = state("nastepna_lekcja")
    assert nxt.state == "Matematyka" and nxt.attributes["in_progress"] is False
    # Kazdy sensor przeplanowal sie raz, na poczatek nastepnej lekcji.
    assert len(timers.calls) == 6
    assert {c[0] for c in timers.calls[3:]} == {_at("2026-10-02T08:55:00")}

    for moment, count in (("2026-10-02T08:55:00", 9), ("2026-10-02T09:40:00", 12)):
        set_now(moment)
        with patch(TRACK, timers):
            for point, callback_, _ in list(timers.calls[-3:]):
                callback_(point)
            await hass.async_block_till_done()
        assert len(timers.calls) == count
    assert state("plan_dzis").attributes["date"] == "2026-10-05"
    assert state("nastepna_lekcja").state == "Historia"


async def test_coordinator_update_reschedules_and_cancels_previous(
    hass: HomeAssistant, mock_config_entry, mock_librus_client, set_now
):
    timers = _Timers()
    await _setup(hass, mock_config_entry, set_now, "2026-10-02T08:10:00", timers)
    coordinator = mock_config_entry.runtime_data.coordinator
    before = len(timers.calls)
    with patch(TRACK, timers):
        coordinator.async_update_listeners()
        await hass.async_block_till_done()
    assert len(timers.calls) == before + 3
    for _, _, unsub in timers.calls[:3]:
        unsub.assert_called_once()


async def test_unload_cancels_timer(
    hass: HomeAssistant, mock_config_entry, mock_librus_client, set_now
):
    timers = _Timers()
    await _setup(hass, mock_config_entry, set_now, "2026-10-02T08:10:00", timers)
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    for _, _, unsub in timers.calls:
        unsub.assert_called_once()
