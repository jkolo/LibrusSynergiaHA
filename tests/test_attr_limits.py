"""Limit 16 KB atrybutow encji (recorder HA) — helper budzetu i rozmiar wszystkich sensorow."""

from __future__ import annotations

import inspect
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.json import json_bytes
from homeassistant.util import dt as dt_util

from custom_components.librus_apix import sensor as sensor_mod
from custom_components.librus_apix.sensor import (
    BEHAVIOR_POINTS_SENSOR,
    SENSORS,
    LibrusNextLessonSensor,
    LibrusPlanDaySensor,
    LibrusRefreshDiagSensor,
    LibrusSensor,
    LibrusSubjectAverageSensor,
    LibrusSubjectGradesSensor,
    _fit_list,
)

LIMIT = 16384
PL = "Zażółć gęślą jaźń "


def _size(attrs) -> int:
    return len(json_bytes(attrs))


def txt(n: int) -> str:
    return (PL * (n // len(PL) + 1))[:n]


# ---------------------------------------------------------------------------
# _fit_list
# ---------------------------------------------------------------------------


def test_fit_list_keeps_everything_when_it_fits():
    items = [{"a": i} for i in range(5)]
    kept, truncated = _fit_list(items, {"x": 1, "items_truncated": False}, "items")
    assert kept == items and truncated is False


def test_fit_list_keeps_prefix_and_flags_truncation():
    items = [{"t": txt(500), "i": i} for i in range(100)]
    base = {"count": 100, "items_truncated": False}
    kept, truncated = _fit_list(items, base, "items", budget=5000)
    assert truncated is True
    assert 0 < len(kept) < 100
    assert kept == items[: len(kept)]
    assert _size({**base, "items": kept}) <= 5000


def test_fit_list_accounts_for_base_attrs():
    items = [{"t": txt(300)} for _ in range(50)]
    small, _ = _fit_list(items, {}, "items", budget=6000)
    big, _ = _fit_list(items, {"blob": txt(3000)}, "items", budget=6000)
    assert len(big) < len(small)


def test_fit_list_priority_keeps_best_items_in_original_order():
    items = [{"d": d, "t": txt(400)} for d in (3, 9, 1, 7, 5, 8, 2, 6, 4, 0)]
    kept, truncated = _fit_list(
        items, {}, "items", budget=1500, priority=lambda i: -i["d"]
    )
    assert truncated is True
    ds = [i["d"] for i in kept]
    assert ds == [d for d in (3, 9, 1, 7, 5, 8, 2, 6, 4, 0) if d in ds]  # original order
    assert 9 in ds and 8 in ds  # najwazniejsze (najwieksze d) zostaja


def test_fit_list_empty():
    assert _fit_list([], {}, "items") == ([], False)


# ---------------------------------------------------------------------------
# Ekstremalne dane
# ---------------------------------------------------------------------------


def _extreme_data() -> dict:
    today = dt_util.now().date()
    absence = lambda i: {  # noqa: E731
        "date": (today - timedelta(days=i)).isoformat(), "subject": "wychowanie fizyczne",
        "period": 5, "teacher": "Kowalska-Nowak Anna", "topic": txt(300),
        "type": "Nieobecność nieusprawiedliwiona", "symbol": "nb",
        "is_unjustified": True, "is_excused": False, "is_late": False, "is_absence": True,
    }
    late = lambda i: dict(absence(i), is_absence=False, is_late=True, type="Spóźnienie", symbol="sp")  # noqa: E731
    subjects = [f"przedmiot {i} {txt(20)}" for i in range(40)]
    grade = lambda s, i: {  # noqa: E731
        "subject": s, "grade": "5+", "value": 5.5, "date": (today - timedelta(days=i)).isoformat(),
        "category": txt(60), "description": txt(300), "description_text": txt(300),
        "weight": 2, "counts": True, "teacher": "Kowalska Anna", "title": txt(300),
        "comment": txt(500), "is_recent": False, "correction_of": None, "corrected_by": None,
        "percent": 91.0, "max_points": 20, "semester": 1, "type": "normal",
    }
    return {
        "attendance": [absence(i) for i in range(300)] + [late(i) for i in range(100)],
        "lesson_topics": [
            {"date": today.isoformat(), "lesson_number": i % 9, "subject": f"przedmiot {i} {txt(30)}",
             "teacher": "Kowalska Anna", "topic": txt(600)} for i in range(300)
        ],
        "notes": [{"id": i, "date": today.isoformat(), "kind": "negative", "category": txt(80),
                   "teacher": "Kowalska Anna", "text": txt(900)} for i in range(200)],
        "announcements": [{"title": txt(300), "author": "Dyrektor Szkoły", "date": today.isoformat(),
                           "description": txt(9000)} for _ in range(50)],
        "homework": [{"subject": f"przedmiot {i % 15}", "topic": txt(150), "category": "Zadanie",
                      "teacher": "Kowalska Anna", "task_date": today.isoformat(),
                      "due_date": (today + timedelta(days=i % 30)).isoformat(),
                      "content": txt(2000), "source": "gateway"} for i in range(60)],
        "schedule": [{"date": (today + timedelta(days=i % 60)).isoformat(), "weekday": "pon",
                      "title": txt(200), "subject": txt(60), "category": "Sprawdzian",
                      "description": txt(2000), "teacher": "Kowalska Anna", "hour": "08:00",
                      "lesson_number": 1, "event_type": "exam" if i % 3 else "other",
                      "is_exam": bool(i % 3), "is_day_off": False} for i in range(300)],
        "upcoming_exams": [{"subject": txt(300), "title": txt(1500), "category": txt(300),
                            "date": today.isoformat(), "hour": "08:00"}],
        "behavior": {
            "entries": [{"date": today.isoformat(), "points": -5, "category": txt(100),
                         "comment": txt(900), "teacher": "Kowalska Anna", "semester": 1}
                        for _ in range(200)],
            "system": "points", "points_sem1": 100, "points_start": 100,
            "grade_sem1": txt(100), "predicted_sem1": txt(100),
        },
        "messages": [{"author": "Kowalska Anna [Nauczyciel] " + txt(80), "title": txt(1500),
                      "date": "2026-10-10 12:00:00", "href": "123456", "unread": True,
                      "has_attachment": True} for _ in range(200)],
        "grades_by_subject": {s: [grade(s, i) for i in range(150)] for s in subjects[:1]}
        | {s: [grade(s, i) for i in range(10)] for s in subjects[1:]},
        "grades": [],
        "librus_averages": {s: {"1": 4.5} for s in subjects},
        "attendance_frequency": {"current": 90.0, "semester_1": 90.0, "semester_2": None, "total": 90.0},
        "attendance_by_subject": {s: {"present": 1, "missed": 1, "total": 2, "frequency": 50.0}
                                  for s in subjects},
        "timetable": [
            {"date": (today + timedelta(days=d)).isoformat(), "lesson_number": n,
             "time_from": f"{8 + n // 6:02d}:{(n % 6) * 10:02d}", "time_to": f"{8 + n // 6:02d}:{(n % 6) * 10 + 5:02d}",
             "subject": txt(200), "teacher_and_classroom": "Nowak Jan s. 12", "info": {},
             "struck": False, "day_off": False, "topic": txt(500)}
            for d in (1, 2) for n in range(80)
        ],
        "current_semester": 1,
        "student_info": MagicMock(name="stu", class_name="1a", number=1, tutor="X", school="Y",
                                  lucky_number=7),
    }


@pytest.fixture(autouse=True)
def _frozen(freezer):
    previous = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Warsaw"))
    freezer.move_to("2026-09-30 05:00:00+02:00")
    yield
    dt_util.set_default_time_zone(previous)


# Klasy encji z sensor.py, ktore test buduje jawnie; nowa klasa bez wpisu tutaj
# (lub w _ABSTRACT) wywala test pokrycia.
_COVERED = {
    LibrusSensor, LibrusSubjectGradesSensor, LibrusSubjectAverageSensor,
    LibrusPlanDaySensor, LibrusNextLessonSensor, LibrusRefreshDiagSensor,
}
_ABSTRACT = {sensor_mod.LibrusPlanSensor}


def test_every_sensor_class_is_covered():
    classes = {
        c for _, c in inspect.getmembers(sensor_mod, inspect.isclass)
        if issubclass(c, SensorEntity) and c.__module__ == sensor_mod.__name__
    }
    assert classes - _ABSTRACT == _COVERED


def _coordinator(data):
    coordinator = MagicMock()
    coordinator.data = data
    coordinator._last_full_refresh = dt_util.now()
    coordinator._step_timestamps = {"grades": dt_util.now(), "messages": None}
    return coordinator


def _entities(data):
    coordinator = _coordinator(data)
    entry = MagicMock(entry_id="e")
    out = []
    for desc in (*SENSORS, BEHAVIOR_POINTS_SENSOR):
        out.append((desc.key, LibrusSensor(coordinator, entry, desc)))
    for subject in data["grades_by_subject"]:
        out.append((f"subject:{subject}", LibrusSubjectGradesSensor(coordinator, subject, entry)))
        out.append((f"avg:{subject}", LibrusSubjectAverageSensor(coordinator, subject, entry)))
    for key, offset in (("plan_dzis", 0), ("plan_jutro", 1)):
        s = LibrusPlanDaySensor(coordinator, entry, key=key, translation_key=key, icon="mdi:x", offset=offset)
        s._view = s._compute_view(dt_util.now())
        out.append((key, s))
    nxt = LibrusNextLessonSensor(coordinator, entry)
    nxt._view = nxt._compute_view(dt_util.now())
    out.append(("next_lesson", nxt))
    out.append(("diag", LibrusRefreshDiagSensor(coordinator, entry)))
    return out


def test_all_sensors_attributes_fit_recorder_limit():
    too_big = {}
    for key, ent in _entities(_extreme_data()):
        size = _size(ent.extra_state_attributes)
        if size >= LIMIT:
            too_big[key] = size
    assert not too_big


def test_extreme_data_actually_exercises_the_budget():
    """Straznik testu: dane musza byc na tyle duze, by lista byla przycieta."""
    sizes = {k: _size(e.extra_state_attributes) for k, e in _entities(_extreme_data())}
    assert max(sizes.values()) > 8000
