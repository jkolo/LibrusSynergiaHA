"""Oceny punktowe ("Oceny punktowe" na stronie ocen): parser, deduplikacja, srednia procentowa.

HTML wierszy oparty na fragmencie z issue #22 forka procaktomasz/LibrusSynergiaHA
(MIT, tests/test_oceny_punktowe.py i test_oceny_nowy_schemat.py), zanonimizowany.
"""

from __future__ import annotations

from .event_helpers import last_event

from collections import defaultdict
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.librus_apix import (
    LibrusApiClient,
    _current_semester,
    _merge_point_grades,
    _parse_point_grades,
)
from custom_components.librus_apix.sensor import _grade_average, _grade_average_percent


def _a(kategoria, data, href_id, wartosc, extra=""):
    return (
        '<span class="grade-box" style="float: left; background-color:#FFD700; ">'
        f'<a title="Kategoria: {kategoria}&lt;br&gt;Data: {data}&lt;br&gt;Nauczyciel: Nazwisko Imie'
        f'&lt;br&gt;Licz do wyniku: TAK&lt;br&gt;Licz do puli: TAK&lt;br&gt;Dodał: Nazwisko Imie{extra}" '
        f'href="/przegladaj_oceny_punktowe/szczegoly/{href_id}">{wartosc}</a></span>'
    )


WIERSZ_WF = (
    '<tr class="line0"><td class="center micro screen-only">'
    '<img src="/images/tree_colapsed.png" id="przedmioty_OP_96760_node" onclick="showHideOP.ShowHide(96760);"></td>'
    '<td>Wychowanie fizyczne</td><td class="">'
    + _a("Aktywność  (0-100)", "2026-09-21 (pon.)", 17169, "100")
    + _a("Siatka Gra (0-100)", "2026-09-28 (pon.)", 31421, "80", "&lt;br/&gt;Obowiązek wyk. zadania: TAK")
    + _a("Praca na WF (0-100)", "2026-09-29 (wt.)", 35028, "100",
         "&lt;br/&gt;Data zapowiedzi: 2024-09-03&lt;br/&gt;Data realizacji: 2025-06-20")
    + '</td><td class="center"> - </td><td>Brak ocen</td><td class="center"> - </td><td class="center"> - </td></tr>'
    '<tr class="line1" name="przedmioty_OP_all" id="przedmioty_OP_96760" style="display: none;">'
    '<td>&nbsp;</td><td colspan="9"><img id="przedmioty_OP_x"></td></tr>'
)

WIERSZ_SKALA_20_II_OKRES = (
    '<tr class="line1"><td class="center micro screen-only">'
    '<img id="przedmioty_OP_11111_node"></td>'
    '<td>Matematyka</td><td>Brak ocen</td><td class="center"> - </td><td class="">'
    + _a("Kartkówka (0-20)", "2027-03-02 (wt.)", 50001, "14")
    + '</td><td class="center"> - </td><td class="center"> - </td></tr>'
)

ZWYKLA_OCENA = (
    '<tr class="line0"><td class="center micro screen-only"><img id="przedmioty_12_node"></td>'
    '<td>Fizyka</td><td><span class="grade-box"><a title="Kategoria: sprawdzian&lt;br&gt;Data: 2026-09-20 (pn.)" '
    'href="/przegladaj_oceny/szczegoly/1">5</a></span></td></tr>'
)


def _strona(*wiersze):
    return '<table class="decorated stretch"><tbody>' + "".join(wiersze) + "</tbody></table>"


def test_parses_point_grades_section():
    oceny = _parse_point_grades(_strona(WIERSZ_WF))
    assert [o["grade"] for o in oceny] == ["100", "80", "100"]
    first, net, _ = oceny
    assert first["subject"] == "wychowanie fizyczne"
    assert first["category"] == "Aktywność"
    assert first["max_points"] == 100
    assert first["percent"] == 100.0
    assert first["date"] == "2026-09-21"
    assert first["teacher"] == "Nazwisko Imie"
    assert first["semester"] == 1
    assert first["counts"] is True
    assert first["type"] == "points"
    assert first["value"] is None
    assert first["weight"] is None
    assert net["category"] == "Siatka Gra"
    assert net["percent"] == 80.0


def test_other_scale_and_second_semester():
    (o,) = _parse_point_grades(_strona(WIERSZ_SKALA_20_II_OKRES))
    assert o["semester"] == 2
    assert o["max_points"] == 20
    assert o["percent"] == 70.0


def test_not_counted_flag_is_tri_state():
    html = _strona(WIERSZ_WF.replace("Licz do wyniku: TAK", "Licz do wyniku: NIE", 1))
    assert _parse_point_grades(html)[0]["counts"] is False


def test_regular_grades_and_garbage_are_ignored():
    assert _parse_point_grades(_strona(ZWYKLA_OCENA)) == []
    assert _parse_point_grades("<html></html>") == []
    assert _parse_point_grades("") == []


# --- deduplikacja z ocenami z biblioteki ---


def _lib(subject, grade, date, category="Sprawdzian"):
    return {"subject": subject, "grade": grade, "date": date, "category": category,
            "type": "numeric", "semester": 1}


def _pt(subject, grade, date, category="Sprawdzian", percent=None, max_points=None, semester=1):
    return {"subject": subject, "grade": grade, "date": date, "category": category,
            "type": "points", "percent": percent, "max_points": max_points,
            "semester": semester, "counts": True, "teacher": "t"}


def test_point_grade_replaces_library_duplicate():
    library = [_lib("fizyka", "100", "2026-10-20"), _lib("fizyka", "99", "2026-10-13")]
    points = [
        _pt("fizyka", "100", "2026-10-20"),
        _pt("fizyka", "99", "2026-10-13"),
        _pt("fizyka", "87", "2026-10-06", "Aktywność", 87.0, 100),
    ]
    merged = _merge_point_grades(library, points, 1)
    assert sorted(g["grade"] for g in merged) == ["100", "87", "99"]
    assert all(g["type"] == "points" for g in merged)


def test_point_version_wins_with_scale_and_clean_category():
    library = [_lib("fizyka", "14", "2026-10-19", "kartkówka (0-20)")]
    points = [_pt("fizyka", "14", "2026-10-19", "kartkówka", 70.0, 20)]
    (g,) = _merge_point_grades(library, points, 1)
    assert g["percent"] == 70.0
    assert g["category"] == "kartkówka"


def test_two_identical_point_grades_replace_one_each():
    library = [_lib("fizyka", "100", "2026-10-20")] * 2
    point = _pt("fizyka", "100", "2026-10-20", percent=100.0, max_points=100)
    merged = _merge_point_grades(library, [dict(point), dict(point)], 1)
    assert [g["type"] for g in merged] == ["points", "points"]


def test_three_points_against_two_library_copies_adds_the_extra():
    library = [_lib("fizyka", "100", "2026-10-20")] * 2
    point = _pt("fizyka", "100", "2026-10-20")
    assert len(_merge_point_grades(library, [dict(point)] * 3, 1)) == 3


def test_regular_grade_with_same_text_and_day_is_not_replaced_by_a_point_grade():
    """Zwykle "5" i punktowe "5" tego samego dnia (inne kategorie) to dwie oceny."""
    library = [_lib("fizyka", "5", "2026-10-20", "sprawdzian")]
    points = [_pt("fizyka", "5", "2026-10-20", "Aktywność", 5.0, 100)]
    merged = _merge_point_grades(library, points, 1)
    assert [g["type"] for g in merged] == ["numeric", "points"]


def test_library_entry_with_point_range_in_category_is_replaced_whatever_the_name():
    library = [_lib("fizyka", "14", "2026-10-19", "Kartkówka (0-20)")]
    points = [_pt("fizyka", "14", "2026-10-19", "kartkówka", 70.0, 20)]
    assert [g["type"] for g in _merge_point_grades(library, points, 1)] == ["points"]


def test_only_the_compatible_library_copy_is_replaced():
    library = [
        _lib("fizyka", "5", "2026-10-20", "sprawdzian"),
        _lib("fizyka", "5", "2026-10-20", "Aktywność (0-10)"),
    ]
    points = [_pt("fizyka", "5", "2026-10-20", "Aktywność", 50.0, 10)]
    merged = _merge_point_grades(library, points, 1)
    assert [(g["type"], g["category"]) for g in merged] == [
        ("numeric", "sprawdzian"), ("points", "Aktywność")
    ]


def test_multiline_point_comment_keeps_continuation_lines():
    row = (
        '<tr class="line0"><td class="center micro screen-only"><img id="przedmioty_OP_1_node"></td>'
        "<td>Fizyka</td><td>"
        + _a("Aktywność (0-100)", "2026-09-21 (pon.)", 1, "90",
             "&lt;br&gt;Komentarz: pierwsza linia&lt;br&gt;druga linia&lt;br&gt;trzecia linia")
        + "</td></tr>"
    )
    (grade,) = _parse_point_grades(_strona(row))
    assert grade["comment"] == "pierwsza linia\ndruga linia\ntrzecia linia"


def test_identical_library_grades_are_kept():
    library = [_lib("fizyka", "5", "2026-10-20")] * 2
    assert [g["grade"] for g in _merge_point_grades(library, [], 1)] == ["5", "5"]


def test_subject_match_ignores_case_and_whitespace_and_other_semester_is_dropped():
    library = [_lib("fizyka", "100", "2026-10-20")]
    points = [
        _pt(" Fizyka  ", "100", "2026-10-20"),
        _pt("fizyka", "50", "2027-03-01", semester=2),
    ]
    merged = _merge_point_grades(library, points, 1)
    assert [g["type"] for g in merged] == ["points"]


# --- w pelnym fetchu: ten sam HTML co get_grades, bez dodatkowego zapytania ---


@pytest.fixture
def client():
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._client.GRADES_URL = "https://synergia.librus.pl/przegladaj_oceny/uczen"
    c._token = "fake"
    with patch.object(c, "_apply_headers"):
        yield c


def _fake_get_grades(client, sort_by):
    client.post(client.GRADES_URL, data={"zmiany_logowanie_wszystkie": "1"})
    return [defaultdict(list), defaultdict(list)], {}, [defaultdict(list), defaultdict(list)]


async def test_fetch_reads_point_grades_from_captured_html(hass, client):
    client._client.post.return_value = MagicMock(text=_strona(WIERSZ_WF))
    with patch("custom_components.librus_apix.get_grades", side_effect=_fake_get_grades), patch(
        "custom_components.librus_apix._current_semester", return_value=1
    ):
        grades = await client.async_get_grades()
    assert client._client.post.call_count == 1  # zero dodatkowych zapytan
    assert [g["grade"] for g in grades] == ["100", "80", "100"]
    assert {g["type"] for g in grades} == {"points"}
    assert grades[0]["subject"] == "wychowanie fizyczne"


async def test_broken_point_section_does_not_break_grades_and_marks_them_partial(hass, client):
    client._client.post.return_value = MagicMock(text=_strona(WIERSZ_WF))
    with patch("custom_components.librus_apix.get_grades", side_effect=_fake_get_grades), patch(
        "custom_components.librus_apix._parse_point_grades", side_effect=RuntimeError("boom")
    ):
        assert await client.async_get_grades() == []
    assert client.take_partial() == {"grades"}


async def test_successful_fetch_clears_the_partial_grades_flag(hass, client):
    client._partial.add("grades")
    client._client.post.return_value = MagicMock(text=_strona(WIERSZ_WF))
    with patch("custom_components.librus_apix.get_grades", side_effect=_fake_get_grades), patch(
        "custom_components.librus_apix._current_semester", return_value=1
    ):
        await client.async_get_grades()
    assert "grades" not in client.take_partial()


# --- srednia z ocen punktowych ---


def test_point_grades_have_own_percent_average_not_scale_average():
    grades = [
        {"grade": "100", "type": "points", "percent": 100.0, "counts": True},
        {"grade": "14", "type": "points", "percent": 70.0, "counts": True},
        {"grade": "50", "type": "points", "percent": 50.0, "counts": False},
    ]
    assert _grade_average(grades) is None
    assert _grade_average_percent(grades) == 85.0


# --- po aktualizacji: historyczne oceny punktowe nie odpalaja new_grade ---


async def test_cache_from_before_point_grades_seeds_without_new_grade_events(
    hass, mock_config_entry, mock_librus_client
):
    from unittest.mock import AsyncMock

    from .test_seeding import _grade, _write_cache

    mock_config_entry.add_to_hass(hass)
    # Cache zapisany przez wersje bez ocen punktowych (schemat 1).
    await _write_cache(hass, mock_config_entry, schema=1, version="x", seeded=["grades"])

    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = mock_config_entry.runtime_data.coordinator
    assert coordinator._seeded == set()

    point = _grade("wychowanie fizyczne") | {"grade": "100", "type": "points"}
    mock_librus_client.async_get_grades = AsyncMock(return_value=[_grade("Matematyka"), point])
    with patch.object(coordinator, "_emit_grades") as emit:
        await coordinator.async_refresh()
    emit.assert_not_called()
    assert "grades" in coordinator._seeded


# --- koordynator: czesciowe oceny (blad sekcji punktowej) ---


@pytest.fixture
def coord_client(mock_student_info):
    c = MagicMock()
    c.username = "u"
    c.async_authenticate = AsyncMock(return_value=True)
    c.async_get_student_information = AsyncMock(return_value=mock_student_info)
    c.async_get_grades = AsyncMock(return_value=[_pt("fizyka", "100", "2026-10-20", percent=100.0, max_points=100)])
    for name in (
        "messages", "schedule_events", "timetable_events", "attendance", "homework",
        "notes", "completed_lessons", "announcements",
    ):
        setattr(c, f"async_get_{name}", AsyncMock(return_value=[]))
    c.async_get_behavior = AsyncMock(return_value={})
    c.async_get_librus_averages = AsyncMock(return_value={})
    c.async_get_attendance_stats = AsyncMock(return_value=None)
    c.async_get_homework_assignments = AsyncMock(return_value=None)
    c.take_partial = MagicMock(return_value=set())
    return c


async def test_partial_grades_keep_previous_point_grades_and_are_not_seeded(hass, coord_client):
    from custom_components.librus_apix.coordinator import LibrusDataUpdateCoordinator

    coordinator = LibrusDataUpdateCoordinator(hass, coord_client)
    await coordinator.async_refresh()
    assert "grades" in coordinator._seeded
    coordinator._seeded.discard("grades")  # symuluj cykl, w ktorym "grades" nie bylo jeszcze zapamietane

    # Teraz sekcja punktowa sie nie sparsowala: tylko oceny z biblioteki + znacznik partial.
    coord_client.async_get_grades = AsyncMock(return_value=[_lib("fizyka", "5", "2026-10-21") | {"teacher": "t", "category": "k"}])
    coord_client.take_partial = MagicMock(return_value={"grades"})
    await coordinator.async_refresh()
    kept = [g["type"] for g in coordinator.data["grades"]]
    assert sorted(kept) == ["numeric", "points"]
    assert "grades" not in coordinator._seeded


# --- payload new_grade ---


def test_new_grade_payload_has_percent_type_and_max_points(hass):
    from custom_components.librus_apix.coordinator import (
        EVENT_KEY_NEW_GRADE,
        LibrusDataUpdateCoordinator,
    )

    coordinator = LibrusDataUpdateCoordinator(hass, MagicMock())
    grade = _pt("fizyka", "14", "2026-10-20", percent=70.0, max_points=20) | {"teacher": "t", "category": "k"}
    coordinator._emit_grades([grade])
    payload = coordinator._pending_events[EVENT_KEY_NEW_GRADE][-1]
    assert payload["percent"] == 70.0
    assert payload["type"] == "points"
    assert payload["max_points"] == 20


def test_grade_details_expose_max_points_when_set():
    from custom_components.librus_apix.sensor import _grade_details_view

    details = _grade_details_view([
        {"grade": "14", "percent": 70.0, "max_points": 20}, {"grade": "5"},
    ])
    assert details[0]["max_points"] == 20
    assert "max_points" not in details[1]
