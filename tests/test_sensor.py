"""Tests for the new sensor value/attrs helper functions (PR 2)."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

# These imports will fail until the corresponding helpers are implemented
# in custom_components/librus_apix/sensor.py — that's the RED state.
from custom_components.librus_apix.sensor import (
    _attrs_absences,
    _attrs_announcements,
    _attrs_frequency,
    _attrs_homework,
    _attrs_notes,
    _attrs_latest_absence,
    _attrs_latest_announcement,
    _attrs_latest_grade,
    _attrs_latest_message,
    _attrs_messages,
    _attrs_next_exam,
    _attrs_schedule,
    _val_absences_count,
    _val_announcements_count,
    _val_frequency,
    _val_homework_count,
    _val_notes_count,
    _val_latest_absence,
    _val_latest_announcement,
    _val_latest_grade,
    _val_latest_message,
    _val_next_exam,
    _val_schedule_count,
    _val_unread_count,
)


TODAY = date(2026, 9, 30)


@pytest.fixture(autouse=True)
def _frozen_today(freezer):
    """Sensory licza "dzis" przy odczycie — zamrazamy je na stala date."""
    from homeassistant.util import dt as dt_util

    previous = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Warsaw"))
    freezer.move_to("2026-09-30 12:00:00+02:00")
    yield
    dt_util.set_default_time_zone(previous)


def _iso(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


# ---------------------------------------------------------------------------
# latest_grade
# ---------------------------------------------------------------------------


class TestValLatestGrade:
    def test_empty_grades_returns_none(self):
        assert _val_latest_grade({"grades": []}) is None

    def test_missing_grades_key_returns_none(self):
        assert _val_latest_grade({}) is None

    def test_returns_grade_with_latest_date_iso(self):
        data = {"grades": [
            {"subject": "Mat", "grade": "5", "date": "2026-04-12"},
            {"subject": "Pol", "grade": "3+", "date": "2026-04-15"},
            {"subject": "Hist", "grade": "4", "date": "2026-04-10"},
        ]}
        assert _val_latest_grade(data) == "3+"

    def test_returns_grade_with_latest_date_polish(self):
        # Librus zwraca daty czasem w formacie DD.MM.YYYY.
        data = {"grades": [
            {"subject": "Mat", "grade": "5", "date": "12.04.2026"},
            {"subject": "Pol", "grade": "3+", "date": "15.04.2026"},
        ]}
        assert _val_latest_grade(data) == "3+"


class TestAttrsLatestGrade:
    def test_empty_grades_returns_empty(self):
        assert _attrs_latest_grade({"grades": []}) == {}

    def test_attrs_contain_full_grade_context(self):
        data = {"grades": [
            {
                "subject": "Matematyka",
                "grade": "5",
                "value": 5.0,
                "counts": True,
                "weight": 3,
                "date": "2026-04-15",
                "category": "Sprawdzian",
                "description": "Świetna praca.",
                "title": "Funkcje kwadratowe",
                "teacher": "Anna Nowak",
                "semester": 2,
                "type": "numeric",
            },
        ]}
        attrs = _attrs_latest_grade(data)
        assert attrs["subject"] == "Matematyka"
        assert attrs["grade"] == "5"
        assert attrs["value"] == 5.0
        assert attrs["weight"] == 3
        assert attrs["counts"] is True
        assert attrs["date"] == "2026-04-15"
        assert attrs["category"] == "Sprawdzian"
        assert attrs["description"] == "Świetna praca."
        assert attrs["title"] == "Funkcje kwadratowe"
        assert attrs["teacher"] == "Anna Nowak"


# ---------------------------------------------------------------------------
# _attrs_messages / _val_unread_count
# ---------------------------------------------------------------------------

def _make_msg(i: int, *, unread: bool = False, dismissed: bool = False, attachment: bool = False, recent: bool = False) -> dict:
    return {
        "author": f"Nadawca {i}",
        "title": f"Temat {i}",
        "date": _iso(0) if recent else f"2026-04-{i:02d}",
        "href": f"href_{i}",
        "unread": unread,
        "notification_dismissed": dismissed,
        "has_attachment": attachment,
    }


class TestAttrsMessages:
    def test_is_recent_follows_midnight(self, freezer):
        data = {"messages": [_make_msg(1, recent=True)]}  # dzis
        assert _attrs_messages(data)["has_new_messages"] is True
        freezer.move_to("2026-10-02 00:00:10+02:00")  # dzis + 2 dni
        assert _attrs_messages(data)["has_new_messages"] is False

    def test_empty_messages(self):
        attrs = _attrs_messages({"messages": []})
        assert attrs["messages"] == []
        assert attrs["unread_count"] == 0
        assert attrs["undismissed_count"] == 0
        assert attrs["has_new_messages"] is False

    def test_returns_up_to_ten_messages(self):
        msgs = [_make_msg(i) for i in range(1, 12)]  # 11 wiadomości
        attrs = _attrs_messages({"messages": msgs})
        assert len(attrs["messages"]) == 10  # max 10, nie 5

    def test_fewer_than_ten_returns_all(self):
        msgs = [_make_msg(i) for i in range(1, 4)]  # 3 wiadomości
        attrs = _attrs_messages({"messages": msgs})
        assert len(attrs["messages"]) == 3

    def test_message_fields_mapped_correctly(self):
        msgs = [_make_msg(1, unread=True, attachment=True, recent=True, dismissed=False)]
        attrs = _attrs_messages({"messages": msgs})
        m = attrs["messages"][0]
        assert m["sender"] == "Nadawca 1"
        assert m["title"] == "Temat 1"
        assert m["date"] == _iso(0)
        assert m["href"] == "href_1"
        assert m["unread"] is True
        assert m["has_attachment"] is True
        assert m["is_recent"] is True
        assert m["notification_dismissed"] is False

    def test_unread_count(self):
        msgs = [_make_msg(i, unread=(i % 2 == 0)) for i in range(1, 7)]
        attrs = _attrs_messages({"messages": msgs})
        assert attrs["unread_count"] == 3  # i=2,4,6

    def test_undismissed_count(self):
        # unread=True, dismissed=False → liczy do undismissed
        # unread=True, dismissed=True → nie liczy
        msgs = [
            _make_msg(1, unread=True, dismissed=False),
            _make_msg(2, unread=True, dismissed=True),
            _make_msg(3, unread=False, dismissed=False),
        ]
        attrs = _attrs_messages({"messages": msgs})
        assert attrs["undismissed_count"] == 1

    def test_has_new_messages_true_when_recent(self):
        msgs = [_make_msg(1, recent=True), _make_msg(2)]
        attrs = _attrs_messages({"messages": msgs})
        assert attrs["has_new_messages"] is True

    def test_has_new_messages_false_when_none_recent(self):
        msgs = [_make_msg(1), _make_msg(2)]
        attrs = _attrs_messages({"messages": msgs})
        assert attrs["has_new_messages"] is False


class TestValUnreadCount:
    def test_empty(self):
        assert _val_unread_count({"messages": []}) == 0

    def test_counts_only_unread(self):
        msgs = [_make_msg(i, unread=(i <= 3)) for i in range(1, 6)]
        assert _val_unread_count({"messages": msgs}) == 3


# ---------------------------------------------------------------------------
# latest_message
# ---------------------------------------------------------------------------


class TestValLatestMessage:
    def test_empty_returns_none(self):
        assert _val_latest_message({"messages": []}) is None

    def test_returns_sender_of_first_message(self):
        # Coordinator sortuje messages najnowsze → najstarsze; pierwszy jest
        # tym najnowszym.
        data = {"messages": [
            {"author": "Anna Nowak", "title": "Wycieczka", "date": "2026-04-15",
             "unread": True, "has_attachment": False},
            {"author": "Marek", "title": "Konsultacje", "date": "2026-04-10",
             "unread": False, "has_attachment": False},
        ]}
        assert _val_latest_message(data) == "Anna Nowak"


class TestAttrsLatestMessage:
    def test_empty_returns_empty(self):
        assert _attrs_latest_message({"messages": []}) == {}

    def test_attrs_carry_full_message_context(self):
        data = {"messages": [
            {"author": "Anna", "title": "Wycieczka", "date": _iso(-1),
             "unread": True, "has_attachment": True},
        ]}
        attrs = _attrs_latest_message(data)
        assert attrs["sender"] == "Anna"
        assert attrs["title"] == "Wycieczka"
        assert attrs["date"] == _iso(-1)
        assert attrs["unread"] is True
        assert attrs["has_attachment"] is True
        assert attrs["is_recent"] is True


# ---------------------------------------------------------------------------
# next_exam (state = days_until) + upcoming_exams cleanup
# ---------------------------------------------------------------------------


class TestValNextExam:
    def test_empty_returns_none(self):
        assert _val_next_exam({"upcoming_exams": []}) is None

    def test_returns_days_until_of_first_exam(self):
        # upcoming_exams is sorted ascending by date in coordinator.
        data = {"upcoming_exams": [
            {"subject": "Mat", "title": "Funkcje", "date": _iso(2)},
            {"subject": "Pol", "title": "Lalka", "date": _iso(5)},
        ]}
        assert _val_next_exam(data) == 2

    def test_skips_past_exams_and_recomputes_after_midnight(self, freezer):
        data = {"upcoming_exams": [
            {"subject": "Mat", "title": "Funkcje", "date": _iso(0)},
            {"subject": "Pol", "title": "Lalka", "date": _iso(3)},
        ]}
        assert _val_next_exam(data) == 0
        freezer.move_to("2026-10-01 00:00:10+02:00")
        assert _val_next_exam(data) == 2
        assert _attrs_next_exam(data)["title"] == "Lalka"
        freezer.move_to("2026-10-04 00:00:10+02:00")
        assert _val_next_exam(data) is None
        assert _attrs_next_exam(data) == {}


class TestAttrsNextExam:
    def test_empty_returns_empty(self):
        assert _attrs_next_exam({"upcoming_exams": []}) == {}

    def test_returns_full_exam_context(self):
        data = {"upcoming_exams": [
            {"subject": "Mat", "title": "Funkcje",
             "category": "Sprawdzian", "date": _iso(2), "hour": "10:30"},
        ]}
        attrs = _attrs_next_exam(data)
        assert attrs["subject"] == "Mat"
        assert attrs["title"] == "Funkcje"
        assert attrs["category"] == "Sprawdzian"
        assert attrs["date"] == _iso(2)
        assert attrs["hour"] == "10:30"


def _sched(**kw):
    days = kw.pop("days_until", 2)
    base = {
        "date": _iso(days), "weekday": "piątek", "title": "Sprawdzian",
        "subject": "matematyka", "category": "Sprawdzian", "description": "",
        "teacher": "", "hour": "", "lesson_number": 3, "event_type": "exam",
        "is_exam": True, "is_day_off": False,
        "day_label": "2", "href": "terminarz/szczegoly/1",
        "details": {"Opis": "x"},
    }
    base.update(kw)
    return base


class TestScheduleSensor:
    """sensor.terminarz zastępuje sensor.zapowiedzi (v4.0, BREAKING)."""

    def test_past_days_are_filtered_and_days_until_follows_midnight(self, freezer):
        data = {"schedule": [
            _sched(days_until=-3, title="Stary"),
            _sched(days_until=0, title="Dzis"),
            _sched(days_until=2, title="Za dwa"),
        ]}
        assert _val_schedule_count(data) == 2
        events = _attrs_schedule(data)["events"]
        assert [(e["title"], e["days_until"]) for e in events] == [
            ("Dzis", 0), ("Za dwa", 2),
        ]
        freezer.move_to("2026-10-01 00:00:10+02:00")
        events = _attrs_schedule(data)["events"]
        assert [(e["title"], e["days_until"]) for e in events] == [("Za dwa", 1)]
        assert _attrs_schedule(data)["exams_in_3_days"] == 1

    def test_state_is_count_of_all_events(self):
        data = {"schedule": [_sched(), _sched(event_type="day_off", is_exam=False)]}
        assert _val_schedule_count(data) == 2

    def test_state_zero_when_missing(self):
        assert _val_schedule_count({}) == 0

    def test_attrs_compact_events_without_href_and_details(self):
        attrs = _attrs_schedule({"schedule": [_sched(description="Funkcje")]})
        ev = attrs["events"][0]
        assert ev["description"] == "Funkcje"
        assert ev["weekday"] == "piątek"
        assert ev["is_exam"] is True
        assert "href" not in ev
        assert "details" not in ev
        assert "day_label" not in ev

    def test_attrs_counts_by_type_and_exam_windows(self):
        data = {"schedule": [
            _sched(days_until=1),
            _sched(days_until=5, event_type="quiz"),
            _sched(days_until=10),
            _sched(days_until=20),
            _sched(days_until=0, event_type="day_off", is_exam=False),
        ]}
        attrs = _attrs_schedule(data)
        assert attrs["count"] == 5
        assert attrs["by_type"] == {"exam": 3, "quiz": 1, "day_off": 1}
        assert attrs["exams_in_3_days"] == 1
        assert attrs["exams_in_7_days"] == 2
        assert attrs["exams_in_14_days"] == 3
        assert attrs["exams_total"] == 4

    def test_attrs_fit_recorder_limit(self):
        """HA recorder odrzuca atrybuty > 16 KB — 60 wpisów z długim opisem."""
        import json

        data = {"schedule": [
            _sched(description="x" * 200, teacher="Jan Kowalski")
            for _ in range(60)
        ]}
        attrs = _attrs_schedule(data)
        size = len(json.dumps(attrs, ensure_ascii=False).encode())
        assert size < 16_000
        # Liczniki zawsze liczą całość, lista jest przycięta z flagą.
        assert attrs["count"] == 60
        assert attrs["events_truncated"] is True
        assert 0 < len(attrs["events"]) < 60

    def test_exams_and_readings_survive_truncation(self):
        """Produkcja: ~20 dziennych wpisów „wakat matematyka” przed
        sprawdzianem — przycinanie od końca wypchnęłoby go z listy."""
        filler = [
            _sched(event_type="teacher_absence",
                   is_exam=False, description="x" * 140, days_until=d)
            for d in range(1, 29)
        ] * 3
        exam = _sched(days_until=30, description="Sprawdzian")
        reading = _sched(event_type="reading", is_exam=False,
                         days_until=31, description="Lektury - Katarynka")
        attrs = _attrs_schedule({"schedule": filler + [exam, reading]})

        types = [e["event_type"] for e in attrs["events"]]
        assert "exam" in types and "reading" in types
        assert attrs["events_truncated"] is True
        dates = [e["date"] for e in attrs["events"]]
        assert dates == sorted(dates)

    def test_long_description_is_shortened(self):
        attrs = _attrs_schedule({"schedule": [_sched(description="y" * 500)]})
        desc = attrs["events"][0]["description"]
        assert len(desc) == 150
        assert desc.endswith("…")
        assert attrs["events_truncated"] is False


def _hw(subject="Matematyka", days_until=2, due="auto"):
    if due == "auto":
        due = _iso(days_until)
    return {
        "subject": subject, "category": "Zadanie domowe", "teacher": "Anna",
        "topic": "Funkcje", "task_date": "2026-09-25", "due_date": due,
        "due_date_raw": f"{due} piątek", "href": "9",
    }


class TestHomeworkSensor:
    def test_content_shortened_to_300_and_flagged(self):
        item = {**_hw(), "content": "z" * 500, "source": "gateway"}
        attrs = _attrs_homework({"homework": [item]})
        shown = attrs["homework"][0]
        assert len(shown["content"]) == 300 and shown["content"].endswith("…")
        assert shown["source"] == "gateway"
        assert attrs["content_truncated"] is True

    def test_short_content_kept_whole(self):
        item = {**_hw(), "content": "Zrob zadanie 3.", "source": "gateway"}
        attrs = _attrs_homework({"homework": [item]})
        assert attrs["homework"][0]["content"] == "Zrob zadanie 3."
        assert attrs["content_truncated"] is False

    def test_html_only_items_have_no_content_key(self):
        attrs = _attrs_homework({"homework": [_hw()]})
        assert "content" not in attrs["homework"][0]
        assert attrs["content_truncated"] is False

    def test_content_dropped_when_attributes_would_exceed_budget(self):
        import json as _json

        items = [
            {**_hw(), "content": "z" * 400, "href": str(i), "source": "gateway"}
            for i in range(40)
        ]
        attrs = _attrs_homework({"homework": items})
        assert len(attrs["homework"]) == 40  # lista zostaje w calosci
        assert len(_json.dumps(attrs, ensure_ascii=False).encode()) < 16384
        assert attrs["content_truncated"] is True
        assert any("content" not in h for h in attrs["homework"])
        assert "content" in attrs["homework"][0]  # najblizsze maja tresc

    def test_past_due_filtered_and_windows_follow_midnight(self, freezer):
        data = {"homework": [_hw(days_until=-1), _hw(days_until=2), _hw(days_until=9)]}
        assert _val_homework_count(data) == 2
        assert _attrs_homework(data)["due_in_3_days"] == 1
        freezer.move_to("2026-10-03 00:00:10+02:00")
        attrs = _attrs_homework(data)
        assert attrs["count"] == 1
        assert attrs["due_in_3_days"] == 0
        assert attrs["homework"][0]["days_until"] == 6

    def test_state_is_count(self):
        assert _val_homework_count({"homework": [_hw(), _hw()]}) == 2
        assert _val_homework_count({}) == 0

    def test_attrs(self):
        data = {"homework": [
            _hw(days_until=1),
            _hw("Polski", days_until=5),
            _hw(days_until=12),
            _hw("Polski", days_until=None, due=None),
        ]}
        attrs = _attrs_homework(data)
        assert attrs["count"] == 4
        assert attrs["by_subject"] == {"Matematyka": 2, "Polski": 2}
        assert attrs["due_in_3_days"] == 1
        assert attrs["due_in_7_days"] == 2
        item = attrs["homework"][0]
        assert item["subject"] == "Matematyka"
        assert item["due_date"] == _iso(1)
        assert item["days_until"] == 1
        assert "href" not in item
        assert "due_date_raw" not in item


def _note(note_id: int, kind: str, text: str = "Rozmowy na lekcji.") -> dict:
    return {
        "id": note_id, "date": f"2026-10-{note_id:02d}", "text": text,
        "kind": kind, "category": "Zachowanie", "teacher": "Jan Nowak",
    }


class TestNotesSensor:
    def test_state_is_count(self):
        assert _val_notes_count({"notes": [_note(2, "negative"), _note(1, "positive")]}) == 2
        assert _val_notes_count({}) == 0

    def test_attrs_counts_by_kind_and_latest(self):
        data = {"notes": [
            _note(3, "neutral"), _note(2, "negative"), _note(1, "positive"),
        ]}
        attrs = _attrs_notes(data)
        assert attrs["count"] == 3
        assert (attrs["positive"], attrs["negative"], attrs["neutral"]) == (1, 1, 1)
        assert attrs["latest"]["id"] == 3
        assert [n["id"] for n in attrs["notes"]] == [3, 2, 1]

    def test_attrs_are_bounded_for_recorder(self):
        data = {"notes": [_note(i % 28 + 1, "negative", "x" * 1000) for i in range(60)]}
        attrs = _attrs_notes(data)
        assert len(attrs["notes"]) == 20
        assert attrs["notes_truncated"] is True
        assert len(attrs["notes"][0]["text"]) == 300
        assert len(json.dumps(attrs, ensure_ascii=False).encode()) < 16_000

    def test_empty(self):
        attrs = _attrs_notes({})
        assert attrs["count"] == 0
        assert attrs["latest"] is None
        assert attrs["notes"] == []


# ---------------------------------------------------------------------------
# frekwencja (% obecności bieżącego semestru)
# ---------------------------------------------------------------------------


class TestValFrequency:
    def test_empty_returns_none_not_zero(self):
        # 0.0 udawało prawdziwą frekwencję (produkcja: zawsze 0,0).
        assert _val_frequency({"attendance_frequency": {}}) is None
        assert _val_frequency({"attendance_frequency": {"current": None}}) is None

    def test_returns_current_semester(self):
        data = {"attendance_frequency": {
            "semester_1": 95.0, "semester_2": 88.5, "total": 91.0, "current": 88.5,
        }}
        assert _val_frequency(data) == 88.5


class TestAttrsFrequency:
    def test_empty_returns_empty(self):
        assert _attrs_frequency({"attendance_frequency": {}}) == {}

    def test_attrs_carry_per_semester_and_per_subject(self):
        data = {
            "attendance_frequency": {
                "semester_1": 95.0, "semester_2": 88.5,
                "total": 91.0, "current": 88.5,
            },
            "attendance_by_subject": {
                "Matematyka": {"present": 10, "missed": 1, "frequency": 90.91},
            },
        }
        attrs = _attrs_frequency(data)
        assert attrs["semester_1"] == 95.0
        assert attrs["semester_2"] == 88.5
        assert attrs["total"] == 91.0
        assert attrs["by_subject"] == data["attendance_by_subject"]


# ---------------------------------------------------------------------------
# nieobecnosci (count + listy dat per typ + listy obiektów)
# ---------------------------------------------------------------------------


@pytest.fixture
def attendance_sample():
    """Sample attendance entries spanning all relevant types."""
    return [
        {"date": "2026-04-01", "subject": "Mat", "period": 1, "teacher": "A",
         "topic": "F", "is_present": True, "is_absence": False, "is_late": False,
         "is_unjustified": False, "is_excused": False, "semester": 2},
        {"date": "2026-04-02", "subject": "Pol", "period": 2, "teacher": "B",
         "topic": "L", "is_present": False, "is_absence": True, "is_late": False,
         "is_unjustified": True, "is_excused": False, "semester": 2},
        {"date": "2026-04-03", "subject": "Hist", "period": 3, "teacher": "C",
         "topic": "X", "is_present": False, "is_absence": True, "is_late": False,
         "is_unjustified": False, "is_excused": True, "semester": 2},
        {"date": "2026-04-04", "subject": "Fiz", "period": 4, "teacher": "D",
         "topic": "Y", "is_present": False, "is_absence": False, "is_late": True,
         "is_unjustified": False, "is_excused": False, "semester": 2},
    ]


class TestValAbsencesCount:
    def test_empty_returns_zero(self):
        assert _val_absences_count({"attendance": []}) == 0

    def test_counts_only_absences_and_lates(self, attendance_sample):
        # 1 obecna + 1 unjustified + 1 excused + 1 late = 3 wpisy
        # liczone (nieobecność justified jest niepokonana — patrz spec).
        # Liczymy: total entries marked as absence OR late = 3.
        result = _val_absences_count({"attendance": attendance_sample})
        assert result == 3


class TestAttrsAbsences:
    def test_empty_returns_zeros(self):
        attrs = _attrs_absences({"attendance": []})
        assert attrs["total_absences"] == 0
        assert attrs["unjustified_count"] == 0
        assert attrs["lates_count"] == 0
        assert attrs["excused_count"] == 0
        assert attrs["absence_dates"] == []
        assert attrs["late_dates"] == []
        assert attrs["absences"] == []
        assert attrs["lates"] == []
        # Lista `excused` dublowała `absences` (każdy wpis ma is_excused).
        assert "excused" not in attrs
        assert attrs["absences_truncated"] is False
        assert attrs["lates_truncated"] is False

    def test_buckets_split_correctly(self, attendance_sample):
        attrs = _attrs_absences({"attendance": attendance_sample})
        assert attrs["unjustified_count"] == 1
        assert attrs["excused_count"] == 1
        assert attrs["lates_count"] == 1
        assert attrs["total_absences"] == 2  # unjustified + excused
        assert attrs["absence_dates"] == ["2026-04-02", "2026-04-03"]
        assert attrs["late_dates"] == ["2026-04-04"]

    def test_absences_list_carries_full_context(self, attendance_sample):
        attrs = _attrs_absences({"attendance": attendance_sample})
        # Pierwsza nieobecność (Polski).
        first = attrs["absences"][0]
        assert first["date"] == "2026-04-02"
        assert first["subject"] == "Pol"
        assert first["period"] == 2
        assert first["teacher"] == "B"
        assert first["is_unjustified"] is True


    def test_long_school_year_fits_recorder_limit(self):
        """Produkcja: 63 nieobecności dawały 26,5 KB > 16 KB recordera."""
        entries = [
            {
                "date": f"2026-{m:02d}-{d:02d}", "subject": "edukacja wczesnoszkolna",
                "period": p, "teacher": "Kowalska-Nowakowska Anna",
                "topic": "Temat lekcji " + "x" * 60, "type": "Nieobecność",
                "symbol": "u" if p % 2 else "nb", "is_absence": True,
                "is_excused": bool(p % 2), "is_unjustified": not p % 2,
                "is_late": False,
            }
            for m in (9, 10, 11) for d in range(1, 29) for p in (1, 2)
        ] + [
            {"date": f"2026-10-{d:02d}", "subject": "matematyka", "period": 1,
             "teacher": "Jan", "topic": "", "type": "Spóźnienie", "symbol": "sp",
             "is_absence": False, "is_late": True}
            for d in range(1, 29)
        ]
        attrs = _attrs_absences({"attendance": entries})

        assert attrs["total_absences"] == 168  # liczniki dalej z całości
        assert attrs["absences_truncated"] is True
        assert len(attrs["absences"]) == 30
        # Zostają najnowsze, w kolejności chronologicznej.
        assert attrs["absences"][-1]["date"] == "2026-11-28"
        assert len(attrs["absence_dates"]) == 168
        assert len(json.dumps(attrs, ensure_ascii=False).encode()) < 16_000


# ---------------------------------------------------------------------------
# latest_absence
# ---------------------------------------------------------------------------


class TestLatestAbsence:
    def test_empty_returns_none(self):
        assert _val_latest_absence({"attendance": []}) is None
        assert _attrs_latest_absence({"attendance": []}) == {}

    def test_returns_most_recent_non_present_entry(self, attendance_sample):
        state = _val_latest_absence({"attendance": attendance_sample})
        # Najnowsza nieobecność/spóźnienie po dacie: 2026-04-04 (late, Fiz).
        assert state == "2026-04-04"
        attrs = _attrs_latest_absence({"attendance": attendance_sample})
        assert attrs["subject"] == "Fiz"
        assert attrs["period"] == 4
        assert attrs["is_late"] is True


# ---------------------------------------------------------------------------
# ogloszenia (count + list) + latest_announcement
# ---------------------------------------------------------------------------


@pytest.fixture
def announcements_sample():
    return [
        {"title": "Wycieczka", "author": "Dyrekcja",
         "description": "Klasy 5-8, 12 maja.", "date": "2026-04-15"},
        {"title": "Rekolekcje", "author": "Wychowawca",
         "description": "Trzy dni w marcu.", "date": "2026-03-01"},
    ]


class TestAnnouncementsCount:
    def test_empty_returns_zero(self):
        assert _val_announcements_count({"announcements": []}) == 0

    def test_returns_total_count(self, announcements_sample):
        assert _val_announcements_count(
            {"announcements": announcements_sample}
        ) == 2


class TestAnnouncementsAttrs:
    def test_empty_returns_empty(self):
        attrs = _attrs_announcements({"announcements": []})
        assert attrs["announcements"] == []
        assert attrs["total_count"] == 0

    def test_attrs_carry_top_5_and_count(self, announcements_sample):
        attrs = _attrs_announcements({"announcements": announcements_sample})
        assert attrs["total_count"] == 2
        assert len(attrs["announcements"]) == 2
        # Pierwszy jest najnowszy.
        assert attrs["announcements"][0]["title"] == "Wycieczka"


class TestLatestAnnouncement:
    def test_empty_returns_none(self):
        assert _val_latest_announcement({"announcements": []}) is None
        assert _attrs_latest_announcement({"announcements": []}) == {}

    def test_returns_first_announcement(self, announcements_sample):
        # Coordinator zwraca najnowsze pierwsze; pierwszy jest najnowszy.
        state = _val_latest_announcement(
            {"announcements": announcements_sample}
        )
        assert state == "Wycieczka"
        attrs = _attrs_latest_announcement(
            {"announcements": announcements_sample}
        )
        assert attrs["author"] == "Dyrekcja"
        assert attrs["date"] == "2026-04-15"
        assert "12 maja" in attrs["description"]
