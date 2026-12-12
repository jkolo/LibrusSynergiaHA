"""Dni wolne z terminarza oznaczone w planie lekcji (`day_off`)."""

from __future__ import annotations

from custom_components.librus_apix.coordinator import _mark_days_off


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
