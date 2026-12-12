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
