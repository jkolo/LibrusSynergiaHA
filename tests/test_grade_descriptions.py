"""Opisy ocen: sklejone linie `<br/>` z librus-apix, nowy schemat ocen opisowych, T/np.

Fixture'y oparte na testach forka procaktomasz (test_oceny_nowy_schemat,
test_opis_oceny) — dane zanonimizowane.
"""

from __future__ import annotations

from collections import defaultdict
from unittest.mock import MagicMock, patch

import pytest
from bs4 import BeautifulSoup
from librus_apix.grades import Grade, GradeDescriptive, _get_desc_and_counts

from custom_components.librus_apix import (
    LibrusApiClient,
    _current_semester,
    _grade_description_text,
    _parse_descriptive_desc,
    _tooltip_counts_and_weight,
)

TITLE = (
    "Kategoria: kartkówka<br/>Data: 2026-10-02 (pt.)<br/>Nauczyciel: Jan Kowalski"
    "<br/>Licz do średniej: tak<br/>Waga: 2<br/>Dodał: Jan Kowalski<br/>Komentarz: abc"
)


def _library_desc(title: str = TITLE, grade: str = "5") -> str:
    tag = BeautifulSoup(f'<a title="{title}">{grade}</a>', "lxml").a
    desc, _ = _get_desc_and_counts(tag, grade, "geografia")
    return desc


def test_library_desc_really_glues_lines():
    """Zabezpieczenie testu: biblioteka usuwa `<br/>` bez zastepowania."""
    assert "takWaga: 2" in _library_desc()


def test_counts_and_weight_survive_glued_lines():
    assert _tooltip_counts_and_weight("Licz do średniej: takWaga: 2") == (True, 2)
    assert _tooltip_counts_and_weight("Licz do średniej: nieWaga: 1") == (False, 1)
    assert _tooltip_counts_and_weight(_library_desc()) == (True, 2)


def test_parse_desc_splits_glued_lines_on_keys():
    parsed = _parse_descriptive_desc(_library_desc())
    assert parsed["Kategoria"] == "kartkówka"
    assert parsed["Data"] == "2026-10-02 (pt.)"
    assert parsed["Nauczyciel"] == "Jan Kowalski"
    assert parsed["Licz do średniej"] == "tak"
    assert parsed["Waga"] == "2"
    assert parsed["Dodał"] == "Jan Kowalski"
    assert parsed["Komentarz"] == "abc"


def test_parse_desc_multiline_comment_keeps_continuation_lines():
    desc = "Ocena: 5\nPrzedmiot: x\nKategoria: a\nKomentarz: linia 1\nlinia 2 z dwukropkiem: tak"
    parsed = _parse_descriptive_desc(desc)
    assert parsed["Kategoria"] == "a"
    assert parsed["Komentarz"] == "linia 1\nlinia 2 z dwukropkiem: tak"


def test_comment_before_correction_does_not_swallow_it():
    desc = "Ocena: 4\nPrzedmiot: x\nKomentarz: dobra praca\nPoprawa oceny: 2 (kartkówka)\n"
    parsed = _parse_descriptive_desc(desc)
    assert parsed["Komentarz"] == "dobra praca"
    assert parsed["Poprawa oceny"] == "2 (kartkówka)"


def test_comment_before_correction_glued():
    desc = "Ocena: 4\nPrzedmiot: x\nKomentarz: dobra pracaPoprawa oceny: 2 (kartkówka)"
    parsed = _parse_descriptive_desc(desc)
    assert parsed["Komentarz"] == "dobra praca"
    assert parsed["Poprawa oceny"] == "2 (kartkówka)"


def test_glued_line_start_keys_split_even_after_a_trailing_space():
    # `Dodał: Nowak Anna <br/>Komentarz: abc` -> biblioteka daje "Nowak Anna Komentarz: abc".
    desc = "Ocena: 5\nPrzedmiot: x\nDodał: Nowak Anna Komentarz: abc"
    parsed = _parse_descriptive_desc(desc)
    assert parsed["Dodał"] == "Nowak Anna"
    assert parsed["Komentarz"] == "abc"
    desc = "Ocena: 5\nPrzedmiot: x\nNauczyciel: Jan Kowalski Licz do średniej: tak Waga: 2 Poprawa oceny: 1"
    parsed = _parse_descriptive_desc(desc)
    assert parsed["Nauczyciel"] == "Jan Kowalski"
    assert (parsed["Licz do średniej"], parsed["Waga"], parsed["Poprawa oceny"]) == ("tak", "2", "1")


def test_parse_desc_key_inside_prose_is_not_a_key():
    desc = "Ocena: 5\nPrzedmiot: x\nKategoria: odpowiedz Data: wczoraj"
    assert _parse_descriptive_desc(desc)["Kategoria"] == "odpowiedz Data: wczoraj"


def test_parse_desc_poprawa_oceny():
    desc = "Ocena: 5\nPrzedmiot: x\nPoprawa oceny: 2 (kartkówka)\nLicz do średniej: tak"
    assert _parse_descriptive_desc(desc)["Poprawa oceny"] == "2 (kartkówka)"


# --- tekst opisu: nowy schemat, T/np ---

KONIEC = "Kategoria: sprawdzian\nData: 2026-09-24 (czw.)\nNauczyciel: Kowalska Anna\nDodał: Kowalska Anna"


@pytest.mark.parametrize(
    ("desc", "expected"),
    [
        (f"Ocena: T\nPrzedmiot: Matematyka\nOcena: 45%\n{KONIEC}", "45%"),
        (
            f"Ocena: T\nPrzedmiot: Matematyka\nOcena: Diagnoza wstępna\n\n12/20p\n\n60%\n{KONIEC}",
            "Diagnoza wstępna · 12/20p · 60%",
        ),
        (
            "Ocena: np\nPrzedmiot: Język angielski\nOcena: nieprzygotowany\nKategoria: inna",
            "nieprzygotowany",
        ),
        (
            "Ocena: 5+\nPrzedmiot: Edu\nObszar: Dodawanie\nData: 2026-10-15\n"
            "Nauczyciel: Nowak Anna\nTreść oceny: Bardzo sprawnie liczy\nDodał: Nowak Anna\nKomentarz: \n",
            "Bardzo sprawnie liczy",
        ),
        (f"Ocena: 5\nPrzedmiot: Fizyka\n{KONIEC}\nLicz do średniej: tak", ""),
        ("", ""),
    ],
)
def test_grade_description_text(desc, expected):
    assert _grade_description_text(desc) == expected


# --- fetch: oceny opisowe nowego schematu ---


@pytest.fixture
def client():
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._token = "fake"
    with patch.object(c, "_apply_headers"):
        yield c


def _descriptive(grade: str, desc: str) -> GradeDescriptive:
    return GradeDescriptive(
        "edukacja matematyczna", grade, "2026-10-15", "", desc, _current_semester(), "Nowak Anna"
    )


async def _fetch_descriptive(client, grades):
    desc = [defaultdict(list), defaultdict(list)]
    desc[_current_semester() - 1]["edukacja matematyczna"] = grades
    with patch(
        "custom_components.librus_apix.get_grades",
        return_value=([defaultdict(list), defaultdict(list)], {}, desc),
    ):
        return await client.async_get_grades()


NEW_SCHEMA = (
    "Ocena: {grade}\nPrzedmiot: Edukacja matematyczna\nObszar: Dodawanie i odejmowanie\n"
    "Data: 2026-10-15\nNauczyciel: Nowak Anna\nTreść oceny: Bardzo sprawnie liczy w pamięci\n"
    "Dodał: Nowak Anna\nKomentarz: Zeszyt ćwiczeń\n"
)


async def test_new_schema_gives_category_content_and_comment(hass, client):
    (g,) = await _fetch_descriptive(client, [_descriptive("5+", NEW_SCHEMA.format(grade="5+"))])
    assert g["category"] == "Dodawanie i odejmowanie"
    assert g["description_text"] == "Bardzo sprawnie liczy w pamięci"
    assert g["comment"] == "Zeszyt ćwiczeń"
    assert g["teacher"] == "Nowak Anna"
    assert g["value"] == 5.5
    assert g["type"] == "descriptive"


@pytest.mark.parametrize("symbol", ["W", "Z", "N", "OO"])
async def test_non_numeric_descriptive_values_are_kept_for_display(hass, client, symbol):
    (g,) = await _fetch_descriptive(client, [_descriptive(symbol, NEW_SCHEMA.format(grade=symbol))])
    assert g["grade"] == symbol
    assert g["value"] is None
    assert g["percent"] is None


async def test_empty_descriptive_grade_is_dropped(hass, client):
    assert await _fetch_descriptive(client, [_descriptive("", "")]) == []


async def test_old_schema_skill_still_gives_category(hass, client):
    desc = "Ocena: 4\nPrzedmiot: x\nUmiejętność: Czytanie\nNauczyciel: Nowak Anna\nKomentarz: ok"
    (g,) = await _fetch_descriptive(client, [_descriptive("4", desc)])
    assert g["category"] == "Czytanie"
    assert g["comment"] == "ok"


# --- fetch: T / np dostaja opis ---


async def test_text_grade_gets_description_text(hass, client):
    desc = f"Ocena: T\nPrzedmiot: geografia\nOcena: Diagnoza wstępna\n\n12/20p\n\n60%\n{KONIEC}\n"
    grade = Grade("geografia", "T", False, "2026-09-24", "", desc, _current_semester(),
                  "sprawdzian", "Kowalska Anna", 0)
    numeric = [defaultdict(list), defaultdict(list)]
    numeric[_current_semester() - 1]["geografia"] = [grade]
    with patch(
        "custom_components.librus_apix.get_grades",
        return_value=(numeric, {}, [defaultdict(list), defaultdict(list)]),
    ):
        (g,) = await client.async_get_grades()
    assert g["grade"] == "T"
    assert g["description_text"] == "Diagnoza wstępna · 12/20p · 60%"
    assert g["value"] is None


# --- propagacja do danych koordynatora i atrybutow ---

from custom_components.librus_apix.sensor import _grade_details_view  # noqa: E402


def test_grade_details_expose_description_text_truncated():
    details = _grade_details_view([
        {"grade": "T", "description_text": "x" * 500, "comment": "c" * 500, "title": "t" * 500},
        {"grade": "5"},
    ])
    assert details[0]["description_text"] == "x" * 80
    assert details[0]["comment"] == "c" * 200
    assert details[0]["title"] == "t" * 200
    # Pole opcjonalne — bez opisu nie zajmuje miejsca w atrybutach (16 KB).
    assert "description_text" not in details[1]


async def test_coordinator_copies_description_text_and_comment(hass, mock_student_info):
    from unittest.mock import AsyncMock

    from custom_components.librus_apix.coordinator import LibrusDataUpdateCoordinator

    grade = {
        "subject": "matematyka", "grade": "OO", "value": None, "percent": None,
        "counts": None, "weight": None, "date": "2026-10-15", "category": "Obszar",
        "description": "", "description_text": "Treść", "title": "", "comment": "Komentarz",
        "teacher": "N", "semester": 1, "type": "descriptive",
    }
    client = MagicMock()
    client.username = "u"
    client.async_authenticate = AsyncMock(return_value=True)
    client.async_get_student_information = AsyncMock(return_value=mock_student_info)
    client.async_get_grades = AsyncMock(return_value=[grade])
    for name in (
        "messages", "schedule_events", "timetable_events", "attendance", "homework",
        "notes", "completed_lessons", "announcements",
    ):
        setattr(client, f"async_get_{name}", AsyncMock(return_value=[]))
    client.async_get_behavior = AsyncMock(return_value={})
    client.async_get_librus_averages = AsyncMock(return_value={})
    client.async_get_attendance_stats = AsyncMock(return_value=None)
    client.async_get_homework_assignments = AsyncMock(return_value=None)
    coordinator = LibrusDataUpdateCoordinator(hass, client)
    await coordinator.async_refresh()
    (stored,) = coordinator.data["grades_by_subject"]["matematyka"]
    assert stored["description_text"] == "Treść"
    assert stored["comment"] == "Komentarz"


async def test_old_schema_skill_beats_area_assessed(hass, client):
    desc = "Ocena: 4\nPrzedmiot: x\nObszar oceniania: Język\nUmiejętność: Czytanie\nKomentarz: ok"
    (g,) = await _fetch_descriptive(client, [_descriptive("4", desc)])
    assert g["category"] == "Czytanie"


async def test_category_priority_kategoria_then_obszar_then_skill(hass, client):
    desc = "Ocena: 4\nPrzedmiot: x\nKategoria: K\nObszar: O\nUmiejętność: U\nObszar oceniania: OO"
    (g,) = await _fetch_descriptive(client, [_descriptive("4", desc)])
    assert g["category"] == "K"
    desc = "Ocena: 4\nPrzedmiot: x\nObszar: O\nUmiejętność: U"
    (g,) = await _fetch_descriptive(client, [_descriptive("4", desc)])
    assert g["category"] == "O"


# --- 16 KB: latest_grade przez _grade_detail ---


def test_subject_latest_grade_is_compact():
    from custom_components.librus_apix.sensor import LibrusSubjectGradesSensor

    coordinator = MagicMock()
    coordinator.data = {"grades_by_subject": {"x": [{
        "subject": "x", "grade": "T", "date": "2026-10-01", "is_recent": False,
        "description_text": "d" * 900, "comment": "c" * 900, "title": "t" * 900,
        "category": "k", "teacher": "t", "semester": 1, "type": "numeric",
    }]}}
    latest = LibrusSubjectGradesSensor(
        coordinator, "x", MagicMock(entry_id="e")
    ).extra_state_attributes["latest_grade"]
    assert len(latest["description_text"]) == 80
    assert len(latest["comment"]) == 200
    assert len(latest["title"]) == 200
    assert latest["semester"] == 1
    assert latest["type"] == "numeric"
