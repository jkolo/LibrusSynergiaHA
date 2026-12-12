"""Tests for the calendar platform — attendance and grades calendars (PR 5).

Two new calendars per config entry, on top of legacy `terminarz` + `plan_lekcji`:
- LibrusAttendanceCalendar — `[NIEOBECNOSC]/[SPOZNIENIE]/[ZWOLNIENIE]/...` events.
- LibrusGradesCalendar — `[OCENA 5]/[OCENA 4+]/[OCENA OPISOWA]` events.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.librus_apix.calendar import (
    ATTENDANCE_TAGS,
    LibrusAttendanceCalendar,
    LibrusGradesCalendar,
    _attendance_to_calendar_event,
    _grade_to_calendar_event,
    _homework_to_calendar_event,
    _lesson_to_calendar_event,
    _schedule_event_to_calendar_event,
)


# ---------------------------------------------------------------------------
# _attendance_to_calendar_event
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _warsaw_tz():
    """Godziny z Librusa to czas polski; HA w testach domyslnie ma UTC."""
    previous = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Warsaw"))
    yield
    dt_util.set_default_time_zone(previous)


def test_attendance_to_event_unjustified_absence_has_nieobecnosc_tag():
    raw = {
        "symbol": "nb",
        "type": "Nieobecność",
        "date": "2026-04-15",
        "subject": "Matematyka",
        "teacher": "Anna Nowak",
        "period": 3,
        "topic": "Funkcje kwadratowe",
        "semester": 2,
        "is_present": False,
        "is_absence": True,
        "is_unjustified": True,
        "is_excused": False,
        "is_late": False,
        "is_release": False,
    }
    ev = _attendance_to_calendar_event(raw)
    assert ev is not None
    assert "[NIEOBECNOSC]" in ev.summary
    assert "Matematyka" in ev.summary


def test_attendance_to_event_late_uses_spoznienie_tag():
    raw = {
        "symbol": "sp",
        "type": "Spóźnienie",
        "date": "2026-04-15",
        "subject": "Polski",
        "teacher": "X",
        "period": 1,
        "topic": "",
        "semester": 2,
        "is_late": True,
        "is_absence": False,
        "is_unjustified": False,
        "is_excused": False,
        "is_present": False,
        "is_release": False,
    }
    ev = _attendance_to_calendar_event(raw)
    assert ev is not None
    assert "[SPOZNIENIE]" in ev.summary


def test_attendance_to_event_excused_uses_usprawiedliwiona_tag():
    raw = {
        "symbol": "u",
        "type": "Nieobecność usprawiedliwiona",
        "date": "2026-04-10",
        "subject": "Historia",
        "teacher": "Y",
        "period": 4,
        "topic": "",
        "semester": 2,
        "is_excused": True,
        "is_absence": True,
    }
    ev = _attendance_to_calendar_event(raw)
    assert ev is not None
    assert "[USPRAWIEDLIWIONA]" in ev.summary


def test_attendance_to_event_release_uses_zwolnienie_tag():
    raw = {
        "symbol": "zw",
        "type": "Zwolnienie",
        "date": "2026-04-08",
        "subject": "WF",
        "teacher": "Z",
        "period": 5,
        "topic": "",
        "semester": 2,
        "is_release": True,
    }
    ev = _attendance_to_calendar_event(raw)
    assert ev is not None
    assert "[ZWOLNIENIE]" in ev.summary


def test_attendance_to_event_present_returns_none():
    """Ob. (present) wpisy NIE pojawiaja sie w kalendarzu — to nie wydarzenie."""
    raw = {
        "symbol": "ob",
        "type": "Obecność",
        "date": "2026-04-15",
        "subject": "Matematyka",
        "is_present": True,
    }
    ev = _attendance_to_calendar_event(raw)
    assert ev is None


def test_attendance_to_event_unknown_symbol_returns_none():
    """Zupelnie nieznany symbol nie ma sensownego mapowania — pomijamy."""
    raw = {
        "symbol": "??",
        "date": "2026-04-15",
        "subject": "Matematyka",
    }
    ev = _attendance_to_calendar_event(raw)
    assert ev is None


def test_attendance_to_event_description_contains_period_and_topic():
    raw = {
        "symbol": "nb",
        "type": "Nieobecność",
        "date": "2026-04-15",
        "subject": "Matematyka",
        "teacher": "Anna Nowak",
        "period": 3,
        "topic": "Funkcje kwadratowe",
        "semester": 2,
        "is_unjustified": True,
        "is_absence": True,
    }
    ev = _attendance_to_calendar_event(raw)
    assert ev is not None
    desc = ev.description or ""
    assert "Funkcje kwadratowe" in desc
    assert "Anna Nowak" in desc
    # period 3 → "Lekcja: 3"
    assert "3" in desc


def test_attendance_to_event_is_full_day():
    """Brak mapowania period→godzina w v1 — eventy sa full-day."""
    from datetime import date as _date

    raw = {
        "symbol": "nb",
        "date": "2026-04-15",
        "subject": "Matematyka",
        "is_unjustified": True,
        "is_absence": True,
    }
    ev = _attendance_to_calendar_event(raw)
    assert ev is not None
    # full-day events have date (not datetime) in CalendarEvent
    assert isinstance(ev.start, _date)
    assert ev.start.isoformat() == "2026-04-15"


def test_attendance_to_event_invalid_date_returns_none():
    raw = {"symbol": "nb", "date": "not-a-date", "subject": "X", "is_unjustified": True}
    ev = _attendance_to_calendar_event(raw)
    assert ev is None


# ---------------------------------------------------------------------------
# _grade_to_calendar_event
# ---------------------------------------------------------------------------


def test_grade_to_event_numeric_5_has_ocena_5_tag():
    raw = {
        "subject": "Matematyka",
        "grade": "5",
        "value": 5.0,
        "counts": True,
        "weight": 3,
        "date": "2026-04-12",
        "category": "Sprawdzian",
        "description": "Bardzo dobra praca",
        "teacher": "Anna Nowak",
        "title": "Funkcje kwadratowe",
        "semester": 2,
        "type": "numeric",
    }
    ev = _grade_to_calendar_event(raw)
    assert ev is not None
    assert "[OCENA 5]" in ev.summary
    assert "Matematyka" in ev.summary
    assert "Sprawdzian" in ev.summary


def test_grade_to_event_with_plus_modifier():
    raw = {
        "subject": "Polski",
        "grade": "4+",
        "value": 4.5,
        "date": "2026-04-10",
        "category": "Kartkowka",
        "description": "",
        "teacher": "X",
        "title": "",
        "semester": 2,
        "type": "numeric",
    }
    ev = _grade_to_calendar_event(raw)
    assert ev is not None
    assert "[OCENA 4+]" in ev.summary


def test_grade_to_event_descriptive_uses_opisowa_tag():
    raw = {
        "subject": "Zachowanie",
        "grade": "wzorowe",
        "date": "2026-01-20",
        "category": "Semestralna",
        "description": "Uczeń wzorowo zachowuje się…",
        "teacher": "Y",
        "title": "",
        "semester": 1,
        "type": "descriptive",
    }
    ev = _grade_to_calendar_event(raw)
    assert ev is not None
    assert "[OCENA OPISOWA]" in ev.summary
    assert "Zachowanie" in ev.summary


def test_grade_to_event_description_contains_full_context():
    raw = {
        "subject": "Matematyka",
        "grade": "5",
        "value": 5.0,
        "counts": True,
        "weight": 3,
        "date": "2026-04-12",
        "category": "Sprawdzian",
        "description": "Bardzo dobra praca",
        "teacher": "Anna Nowak",
        "title": "Funkcje kwadratowe",
        "semester": 2,
        "type": "numeric",
    }
    ev = _grade_to_calendar_event(raw)
    assert ev is not None
    desc = ev.description or ""
    assert "Anna Nowak" in desc
    assert "Bardzo dobra praca" in desc
    assert "3" in desc  # waga
    # liczy się do średniej:
    assert "tak" in desc.lower() or "true" in desc.lower()


def test_grade_to_event_unknown_counts_and_weight_are_omitted():
    """Librus without weighted averages gives no "Licz do średniej" / "Waga"."""
    raw = {
        "subject": "Geografia",
        "grade": "3",
        "value": 3.0,
        "counts": None,
        "weight": None,
        "date": "2026-09-27",
        "category": "sprawdzian",
        "teacher": "Anna Nowak",
        "semester": 1,
        "type": "numeric",
    }
    ev = _grade_to_calendar_event(raw)
    assert ev is not None
    desc = ev.description or ""
    assert "Liczy się do średniej" not in desc
    assert "Waga" not in desc


def test_grade_to_event_invalid_date_returns_none():
    raw = {
        "subject": "Mat",
        "grade": "5",
        "date": "",
        "category": "X",
        "type": "numeric",
    }
    ev = _grade_to_calendar_event(raw)
    assert ev is None


def test_grade_to_event_is_full_day():
    from datetime import date as _date

    raw = {
        "subject": "Mat",
        "grade": "5",
        "date": "2026-04-12",
        "category": "Sprawdzian",
        "type": "numeric",
    }
    ev = _grade_to_calendar_event(raw)
    assert ev is not None
    assert isinstance(ev.start, _date)
    assert ev.start.isoformat() == "2026-04-12"


# ---------------------------------------------------------------------------
# _schedule_event_to_calendar_event
# ---------------------------------------------------------------------------


def test_schedule_event_description_contains_opis_and_teacher():
    ev = _schedule_event_to_calendar_event({
        "date": "2026-10-02",
        "title": "Sprawdzian",
        "subject": "matematyka",
        "event_type": "exam",
        "description": "Funkcje liniowe",
        "teacher": "Jan Kowalski",
    })
    assert ev is not None
    assert "Opis: Funkcje liniowe" in ev.description
    assert "Nauczyciel: Jan Kowalski" in ev.description


def test_schedule_event_description_skips_empty_opis():
    ev = _schedule_event_to_calendar_event({
        "date": "2026-10-02",
        "title": "Sprawdzian",
        "subject": "matematyka",
        "event_type": "exam",
        "description": "",
        "teacher": "",
    })
    assert ev is not None
    assert "Opis:" not in ev.description
    assert "Nauczyciel:" not in ev.description


# ---------------------------------------------------------------------------
# Tag table integrity
# ---------------------------------------------------------------------------


def test_attendance_tags_cover_all_known_symbols():
    """ATTENDANCE_TAGS musi pokrywac wszystkie symbole z biblioteki."""
    expected = {"nb", "u", "sp", "zw", "wy", "k", "sz"}
    assert expected.issubset(set(ATTENDANCE_TAGS.keys()))


# ---------------------------------------------------------------------------
# Calendar entity setup wired in async_setup_entry
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# _homework_to_calendar_event
# ---------------------------------------------------------------------------


def _hw(**kw):
    base = {
        "subject": "matematyka", "category": "Zadanie domowe",
        "teacher": "Jan Kowalski", "topic": "Funkcje liniowe",
        "task_date": "2026-09-25", "due_date": "2026-10-02",
        "due_date_raw": "2026-10-02 piątek", "days_until": 7, "href": "1",
    }
    base.update(kw)
    return base


def test_homework_to_event_is_all_day_on_due_date():
    from datetime import date

    ev = _homework_to_calendar_event(_hw())
    assert ev is not None
    assert ev.start == date(2026, 10, 2)
    assert ev.end == date(2026, 10, 3)
    assert ev.summary == "📚 [ZADANIE] matematyka — Zadanie domowe"


def test_homework_to_event_description_has_context():
    ev = _homework_to_calendar_event(_hw())
    assert "Temat: Funkcje liniowe" in ev.description
    assert "Nauczyciel: Jan Kowalski" in ev.description
    assert "Zadane: 2026-09-25" in ev.description


def test_homework_description_has_full_content():
    content = "Linia 1.\nLinia 2. " + "x" * 600
    ev = _homework_to_calendar_event(_hw(content=content))
    assert f"Treść: {content}" in ev.description


def test_homework_description_without_content_has_no_content_line():
    assert "Treść" not in _homework_to_calendar_event(_hw()).description


def test_homework_without_due_date_returns_none():
    assert _homework_to_calendar_event(_hw(due_date=None)) is None


async def test_setup_entry_creates_five_calendars(
    hass: HomeAssistant, mock_librus_client, mock_config_entry
):
    """Setup integracji rejestruje 5 calendar entities per config entry:
    terminarz, plan_lekcji, obecnosci, oceny, zadania (v4.0)."""
    from homeassistant.helpers import entity_registry as er

    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    calendar_entries = [
        e for e in registry.entities.values()
        if e.domain == "calendar" and e.config_entry_id == mock_config_entry.entry_id
    ]
    unique_ids = {e.unique_id for e in calendar_entries}
    assert f"{mock_config_entry.entry_id}_calendar_terminarz" in unique_ids
    assert f"{mock_config_entry.entry_id}_calendar_plan_lekcji" in unique_ids
    assert f"{mock_config_entry.entry_id}_calendar_obecnosci" in unique_ids
    assert f"{mock_config_entry.entry_id}_calendar_oceny" in unique_ids
    assert f"{mock_config_entry.entry_id}_calendar_zadania" in unique_ids
    assert len(calendar_entries) == 5


def test_schedule_reading_has_lektura_tag():
    ev = _schedule_event_to_calendar_event({
        "date": "2026-10-19", "title": "Inne.", "subject": "język polski",
        "event_type": "reading",
        "description": "Lektury - Katarynka, Janko Muzykant.",
    })
    assert ev.summary.startswith("📖 [LEKTURA] język polski")



# ---------------------------------------------------------------------------
# _lesson_to_calendar_event — zastępstwa, odwołania, dni wolne (info z Librusa)
# ---------------------------------------------------------------------------


def _lesson(info: dict) -> dict:
    return {
        "subject": "matematyka", "teacher_and_classroom": "Jan Kowalski s31",
        "date": "2026-10-13", "time_from": "08:00", "time_to": "08:45",
        "weekday": "wtorek", "lesson_number": 1, "info": info,
    }


def test_lesson_substitution_is_readable_and_tagged():
    ev = _lesson_to_calendar_event(_lesson({"zastępstwo": {
        "teacher_swap": "wakat matematyka -> Głuchowska Monika",
        "subject_swap": "",
        "classroom_swap": "s31 -> [brak]",
        "date_added": "2026-10-12 14:03:11",
    }}))
    assert ev.summary == "🔄 [ZASTEPSTWO] 1. matematyka"
    assert "{" not in ev.description and "_swap" not in ev.description
    assert "Zastępstwo" in ev.description
    assert "Nauczyciel: wakat matematyka → Głuchowska Monika" in ev.description
    assert "Sala: s31 → brak" in ev.description
    assert "Przedmiot" not in ev.description  # pusty — pomijany
    assert "Dodano: 2026-10-12 14:03:11" in ev.description


def test_lesson_cancelled_is_tagged():
    ev = _lesson_to_calendar_event(_lesson({"odwołane": ""}))
    assert ev.summary == "❌ [ODWOLANE] 1. matematyka"
    assert "odwołane" in ev.description


def test_lesson_on_school_day_off_is_tagged():
    ev = _lesson_to_calendar_event(_lesson({"dzień wolny szkoły: Dzień Edukacji Narodowej": ""}))
    assert ev.summary == "🏖️ [WOLNE] 1. matematyka"
    assert "dzień wolny szkoły: Dzień Edukacji Narodowej" in ev.description


def test_regular_lesson_has_no_tag():
    ev = _lesson_to_calendar_event(_lesson({}))
    assert ev.summary == "1. matematyka"
    assert ev.description == "Jan Kowalski s31"



def test_schedule_description_has_no_technical_lines():
    ev = _schedule_event_to_calendar_event({
        "date": "2026-10-23", "title": "Prace klasowe sprawdziany.", "subject": "historia",
        "event_type": "exam", "description": "Odkrycia geograficzne",
        "teacher": "Golenia Rafał", "day_label": "23", "hour": "unknown",
        "lesson_number": "unknown",
    })
    assert "unknown" not in ev.description
    assert "event_type" not in ev.description
    assert "Dzień:" not in ev.description
    assert ev.description == "Opis: Odkrycia geograficzne\nNauczyciel: Golenia Rafał"


def test_schedule_description_keeps_real_lesson_number():
    ev = _schedule_event_to_calendar_event({
        "date": "2026-10-23", "title": "Sprawdzian", "subject": "historia",
        "event_type": "exam", "lesson_number": 7, "hour": "",
    })
    assert "Lekcja nr: 7" in ev.description


# ---------------------------------------------------------------------------
# Plan lekcji: przesuniecie, przekreslona lekcja, dzien wolny z terminarza
# ---------------------------------------------------------------------------


def test_lesson_shifted_here_is_tagged_przesunieta():
    ev = _lesson_to_calendar_event(_lesson({"przesunięcie": {
        "teacher_swap": "A -> A", "subject_swap": "Historia",
        "classroom_swap": "25 -> [brak]", "date_added": "2026-11-08 nd.",
    }}))
    assert ev.summary == "↔️ [PRZESUNIETA] 1. matematyka"


def test_struck_lesson_is_cancelled_even_with_a_shift_note():
    """Przekreslona komorka ma klucz "przesuniecie", ale lekcji tu nie ma."""
    period = _lesson({"przesunięcie": {"teacher_swap": "", "subject_swap": "",
                                       "classroom_swap": "", "date_added": ""}})
    period["struck"] = True
    ev = _lesson_to_calendar_event(period)
    assert ev.summary == "❌ [ODWOLANE] 1. matematyka"
    assert "przekreślona" in ev.description


def test_struck_flag_alone_is_cancelled():
    period = _lesson({})
    period["struck"] = True
    assert _lesson_to_calendar_event(period).summary == "❌ [ODWOLANE] 1. matematyka"


def test_day_off_from_schedule_wins_over_other_tags():
    period = _lesson({"zastępstwo": {"teacher_swap": "a -> b"}})
    period["day_off"] = True
    assert _lesson_to_calendar_event(period).summary == "🏖️ [WOLNE] 1. matematyka"


def test_day_off_false_and_missing_do_not_tag():
    for extra in ({"day_off": False, "struck": False}, {}):
        period = {**_lesson({}), **extra}
        assert _lesson_to_calendar_event(period).summary == "1. matematyka"


def test_lesson_number_zero_is_kept_in_summary():
    period = _lesson({})
    period["lesson_number"] = 0
    assert _lesson_to_calendar_event(period).summary == "0. matematyka"
    period["lesson_number"] = None
    assert _lesson_to_calendar_event(period).summary == "matematyka"


def test_schedule_event_uses_real_hours_from_to_and_link():
    from datetime import datetime

    ev = _schedule_event_to_calendar_event({
        "date": "2026-11-28", "title": "Spotkanie / lekcja online", "subject": "",
        "event_type": "other", "hour": "08:55", "hour_to": "10:35",
        "lesson_number": "unknown", "link": "https://liblink.pl/abc",
    })
    assert isinstance(ev.start, datetime)
    assert (ev.start.hour, ev.start.minute) == (8, 55)
    assert (ev.end.hour, ev.end.minute) == (10, 35)
    assert "Godzina: 08:55 - 10:35" in ev.description
    assert "Lekcja nr" not in ev.description
    assert "Link: https://liblink.pl/abc" in ev.description


def test_schedule_event_without_hour_to_keeps_45_minutes():
    ev = _schedule_event_to_calendar_event({
        "date": "2026-11-28", "title": "x", "event_type": "other", "hour": "08:00",
    })
    assert (ev.end - ev.start).total_seconds() == 45 * 60


@pytest.mark.parametrize(
    ("event_type", "prefix"),
    [
        ("cancelled", "❌ [ODWOLANE]"),
        ("substitution", "🔄 [ZASTEPSTWO]"),
        ("lesson_shift", "↔️ [PRZESUNIECIE]"),
        ("trip", "🚌 [WYCIECZKA]"),
        ("parent_meeting", "👪 [ZEBRANIE]"),
    ],
)
def test_schedule_new_event_types_have_tags(event_type, prefix):
    ev = _schedule_event_to_calendar_event({
        "date": "2026-11-28", "title": "Wpis", "subject": "", "event_type": event_type,
    })
    assert ev.summary.startswith(prefix)


# ---------------------------------------------------------------------------
# async_get_events: nakladanie przedzialow
# ---------------------------------------------------------------------------


class _Coord:
    def __init__(self, data):
        self.data = data


def _calendar_with(data, cls):
    cal = cls.__new__(cls)
    cal.coordinator = _Coord(data)
    return cal


def _lesson_row(date, start, end, nr=3):
    return {
        "date": date, "time_from": start, "time_to": end, "subject": "Matematyka",
        "teacher_and_classroom": "", "lesson_number": nr, "info": {},
    }


async def test_calendar_returns_lesson_in_progress_at_window_start(hass: HomeAssistant):
    from custom_components.librus_apix.calendar import LibrusTimetableCalendar

    tz = dt_util.DEFAULT_TIME_ZONE
    cal = _calendar_with({"timetable": [_lesson_row("2026-10-05", "10:00", "10:45")]},
                         LibrusTimetableCalendar)
    # Okno zaczyna sie w trakcie lekcji.
    events = await cal.async_get_events(
        hass, datetime(2026, 10, 5, 10, 20, tzinfo=tz), datetime(2026, 10, 5, 23, 0, tzinfo=tz)
    )
    assert len(events) == 1
    # Okno konczy sie przed startem lekcji i konczy dokladnie na jej poczatku: brak.
    assert await cal.async_get_events(
        hass, datetime(2026, 10, 5, 8, 0, tzinfo=tz), datetime(2026, 10, 5, 10, 0, tzinfo=tz)
    ) == []
    # Okno zaczyna sie dokladnie na koncu lekcji: brak.
    assert await cal.async_get_events(
        hass, datetime(2026, 10, 5, 10, 45, tzinfo=tz), datetime(2026, 10, 5, 12, 0, tzinfo=tz)
    ) == []


async def test_calendar_returns_all_day_event_overlapping_window(hass: HomeAssistant):
    from custom_components.librus_apix.calendar import LibrusHomeworkCalendar

    tz = dt_util.DEFAULT_TIME_ZONE
    cal = _calendar_with(
        {"homework": [_hw(due_date="2026-10-05")]}, LibrusHomeworkCalendar
    )
    # Okno w srodku dnia 5.10 przecina wpis calodzienny, chociaz jego start (00:00) jest przed oknem.
    events = await cal.async_get_events(
        hass, datetime(2026, 10, 5, 12, 0, tzinfo=tz), datetime(2026, 10, 5, 13, 0, tzinfo=tz)
    )
    assert len(events) == 1
    assert await cal.async_get_events(
        hass, datetime(2026, 10, 6, 0, 0, tzinfo=tz), datetime(2026, 10, 7, 0, 0, tzinfo=tz)
    ) == []


def test_lesson_hours_are_polish_wall_clock_with_utc_ha_timezone():
    dt_util.set_default_time_zone(dt_util.get_time_zone("UTC"))
    event = _lesson_to_calendar_event(_lesson_row("2026-12-02", "08:00", "08:45", nr=1))
    assert event.start.isoformat() == "2026-12-02T07:00:00+00:00"  # CET = UTC+1
    event = _lesson_to_calendar_event(_lesson_row("2026-10-02", "08:00", "08:45", nr=1))
    assert event.start.isoformat() == "2026-10-02T06:00:00+00:00"  # CEST = UTC+2
