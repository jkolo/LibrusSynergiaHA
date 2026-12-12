"""Parser planu lekcji: przesuniecia (wpisy przekreslone), myslniki, bledne podpowiedzi.

HTML komorek wg prawdziwego planu (13.11.2026, lekcje 1 i 2 zamienione miejscami),
dane zanonimizowane. Ported from procaktomasz/LibrusSynergiaHA 7750538, 4ba8424,
18e2587, 0a1ac40 (MIT).
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from librus_apix.exceptions import ParseError, TokenError
from librus_apix.timetable import get_timetable as library_get_timetable

from custom_components.librus_apix.timetable_parser import parse_week, week_param


def _tooltip(z, na, subject, teacher, room):
    title = (
        f"&lt;b&gt;Data:&lt;/b&gt; 2026-11-09&lt;br&gt;&lt;b&gt;Nr lekcji:&lt;/b&gt; {z} -&gt; {na}"
        f"&lt;br&gt;&lt;b&gt;Klasa:&lt;/b&gt; 7a SZKOLA&lt;br&gt;&lt;b&gt;Nauczyciel:&lt;/b&gt; "
        f"{teacher} -&gt; {teacher}&lt;br&gt;&lt;b&gt;Przedmiot:&lt;/b&gt; {subject}"
        f"&lt;br&gt;&lt;b&gt;Sala:&lt;/b&gt; {room} -&gt; [brak]&lt;br&gt;&lt;b&gt;Uwaga:&lt;/b&gt; "
        f"Przesunięcie&lt;br&gt;&lt;b&gt;Data dodania:&lt;/b&gt; 2026-11-08 nd."
    )
    return (
        f'<a href="javascript:void(0);" title="{title}">'
        '<div class="center plan-lekcji-info">przesunięcie</div></a>'
    )


def _entry(subject, teacher):
    return f'<div class="text"><b>{subject}</b><br/>- {teacher}</div>'


LESSON_1 = (
    "<s></s>"
    + _tooltip(1, 2, "Matematyka", "Nauczyciel A", "110")
    + "<s>" + _entry("Matematyka", "Nauczyciel A") + "</s>"
    + _tooltip(2, 1, "Historia", "Nauczyciel B", "25")
    + _entry("Historia", "Nauczyciel B")
)
LESSON_2 = (
    "<s></s>"
    + _tooltip(2, 1, "Historia", "Nauczyciel B", "25")
    + "<s>" + _entry("Historia", "Nauczyciel B") + "</s>"
    + _tooltip(1, 2, "Matematyka", "Nauczyciel A", "110")
    + _entry("Matematyka", "Nauczyciel A")
)
ONLY_STRUCK = (
    "<s></s>"
    + _tooltip(3, 7, "Fizyka", "Nauczyciel C", "12")
    + "<s>" + _entry("Fizyka", "Nauczyciel C") + "</s>"
)
GROUPS = _entry("Język angielski", "Nauczyciel D") + _entry("Informatyka", "Nauczyciel E")


def _substitution_title():
    return (
        "&lt;b&gt;Nauczyciel:&lt;/b&gt; Nauczyciel A -&gt; Nauczyciel F&lt;br&gt;"
        "&lt;b&gt;Przedmiot:&lt;/b&gt; Matematyka&lt;br&gt;"
        "&lt;b&gt;Sala:&lt;/b&gt; 110 -&gt; 12&lt;br&gt;"
        "&lt;b&gt;Data dodania:&lt;/b&gt; 2026-11-20"
    )


SUBSTITUTION = (
    f'<a href="javascript:void(0);" title="{_substitution_title()}">'
    '<div class="center plan-lekcji-info">zastępstwo</div></a>'
    + _entry("Matematyka", "Nauczyciel F")
)
SUBSTITUTION_SEPARATED = (
    f'<a href="javascript:void(0);" title="{_substitution_title()}">'
    '<div class="center plan-lekcji-info">zastępstwo</div></a><br/>'
    + _entry("Matematyka", "Nauczyciel F")
)


def _html(*monday_cells):
    rows = []
    for nr, cell in enumerate(monday_cells, start=1):
        tds = "".join(
            f'<td class="line1" id="timetableEntryBox" data-date="2026-11-{9 + d:02d}" '
            f'data-time_from="08:00" data-time_to="08:45">{cell if d == 0 else ""}</td>'
            for d in range(7)
        )
        rows.append(f'<tr class="line1"><td class="center">{nr}</td>{tds}</tr>')
    return f'<html><body><table class="decorated plan-lekcji">{"".join(rows)}</table></body></html>'


def _monday(*cells):
    return parse_week(_html(*cells))[0]


def test_shift_takes_the_current_entry_not_the_glued_pair():
    l1, l2 = _monday(LESSON_1, LESSON_2)

    assert l1.subject == "Historia"
    assert l1.teacher_and_classroom == "Nauczyciel B"
    assert l1.struck is False
    assert l1.info["przesunięcie"]["subject_swap"] == "Historia"

    assert l2.subject == "Matematyka"
    assert l2.teacher_and_classroom == "Nauczyciel A"
    assert l2.struck is False
    assert l2.info["przesunięcie"]["subject_swap"] == "Matematyka"


def test_library_glues_the_shifted_pair_which_is_the_bug_we_fix():
    """Dowod, ze fixture odtwarza blad biblioteki (przedmiot sklejony)."""
    client = SimpleNamespace(
        TIMETABLE_URL="x",
        post=lambda url, data: SimpleNamespace(text=_html(LESSON_1)),
    )
    lib = library_get_timetable(client, datetime(2026, 11, 9))[0][0]
    assert lib.subject == "Matematyka / Historia"


def test_struck_only_cell_is_kept_and_flagged():
    (lesson,) = _monday(ONLY_STRUCK)
    assert lesson.subject == "Fizyka"
    assert lesson.struck is True
    assert "przesunięcie" in lesson.info


@pytest.mark.parametrize("cell", [SUBSTITUTION, SUBSTITUTION_SEPARATED])
def test_substitution_keeps_change_description(cell):
    (lesson,) = _monday(cell)
    assert lesson.subject == "Matematyka"
    assert lesson.struck is False
    assert lesson.info["zastępstwo"]["teacher_swap"] == "Nauczyciel A -> Nauczyciel F"
    assert lesson.info["zastępstwo"]["classroom_swap"] == "110 -> 12"


def test_groups_and_empty_cell_like_the_library():
    groups, empty = _monday(GROUPS, "")
    assert groups.subject == "Język angielski / Informatyka"
    assert groups.teacher_and_classroom == "Nauczyciel D / Nauczyciel E"
    assert groups.struck is False
    assert groups.info == {}
    assert empty.subject == ""
    assert empty.struck is False


def test_hyphenated_subject_does_not_leak_into_teacher():
    (lesson,) = _monday(_entry("zajęcia praktyczno-techniczne", "Nowak Jan s. 12"))
    assert lesson.subject == "zajęcia praktyczno-techniczne"
    assert lesson.teacher_and_classroom == "Nowak Jan s. 12"
    # biblioteka dzieli po kazdym myslniku — dowod bledu
    client = SimpleNamespace(
        TIMETABLE_URL="x",
        post=lambda url, data: SimpleNamespace(
            text=_html(_entry("zajęcia praktyczno-techniczne", "Nowak Jan s. 12"))
        ),
    )
    lib = library_get_timetable(client, datetime(2026, 11, 9))[0][0]
    assert lib.teacher_and_classroom != "Nowak Jan s. 12"


def test_double_barrelled_teacher_surname_is_kept():
    (lesson,) = _monday(_entry("Chemia", "Kowalska-Nowak Anna"))
    assert lesson.teacher_and_classroom == "Kowalska-Nowak Anna"


def test_tooltip_line_without_colon_does_not_lose_the_week():
    title = "Zmiana planu&lt;br&gt;&lt;b&gt;Nauczyciel:&lt;/b&gt; A -&gt; B&lt;br&gt;&lt;b&gt;Przedmiot:&lt;/b&gt; Fizyka"
    cell = (
        f'<a href="x" title="{title}"><div class="center plan-lekcji-info">zastępstwo</div></a>'
        + _entry("Fizyka", "B")
    )
    (lesson,) = _monday(cell)
    assert lesson.subject == "Fizyka"
    assert lesson.info["zastępstwo"]["teacher_swap"] == "A -> B"
    assert lesson.info["zastępstwo"]["subject_swap"] == "Fizyka"


def test_label_without_tooltip_is_kept_as_empty_info():
    cell = '<div class="center plan-lekcji-info">odwołane</div>' + _entry("Fizyka", "B")
    (lesson,) = _monday(cell)
    assert lesson.info == {"odwołane": ""}


def test_period_times_weekday_and_number():
    (lesson,) = _monday(_entry("Fizyka", "B"))
    assert (lesson.date, lesson.date_from, lesson.date_to) == ("2026-11-09", "08:00", "08:45")
    assert lesson.weekday == "Monday"
    assert lesson.number == 1


def test_no_timetable_table_is_parse_error():
    with pytest.raises(ParseError):
        parse_week("<html><body>nic</body></html>")


def test_missing_weekday_cells_are_parse_error_not_index_error():
    broken = (
        '<html><body><table class="decorated plan-lekcji"><tr class="line1">'
        '<td class="center">1</td><td class="line1" id="timetableEntryBox" '
        'data-date="2026-11-09" data-time_from="8" data-time_to="9"></td></tr></table></body></html>'
    )
    with pytest.raises(ParseError):
        parse_week(broken)


def test_no_access_page_raises_token_error():
    with pytest.raises(TokenError):
        parse_week('<html><body><h2 class="inside">Brak dostępu</h2></body></html>')


def test_week_param():
    assert week_param(datetime(2026, 11, 9)) == "2026-11-09_2026-11-15"


# ---------------------------------------------------------------------------
# Wpiecie w LibrusApiClient: wlasny parser, fallback tylko przy bledzie parsowania
# ---------------------------------------------------------------------------

from datetime import date, timedelta  # noqa: E402
from unittest.mock import MagicMock, patch  # noqa: E402

from librus_apix.timetable import Period as LibraryPeriod  # noqa: E402

from custom_components.librus_apix import LibrusApiClient  # noqa: E402


@pytest.fixture
def client():
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._client.TIMETABLE_URL = "https://synergia.librus.pl/przegladaj_plan_lekcji"
    c._token = "fake"
    with patch.object(c, "_apply_headers"), patch("custom_components.librus_apix.time.sleep"):
        yield c


def _this_monday() -> date:
    today = date.today()
    return today - timedelta(days=today.weekday())


def _week_html(monday: date, *cells: str) -> str:
    rows = []
    for nr, cell in enumerate(cells, start=1):
        tds = "".join(
            f'<td class="line1" id="timetableEntryBox" data-date="{(monday + timedelta(days=d)).isoformat()}" '
            f'data-time_from="08:00" data-time_to="08:45">{cell if d == 0 else ""}</td>'
            for d in range(7)
        )
        rows.append(f'<tr class="line1"><td class="center">{nr}</td>{tds}</tr>')
    return f'<html><body><table class="decorated plan-lekcji">{"".join(rows)}</table></body></html>'


async def test_client_uses_own_parser_and_posts_the_week(hass, client):
    monday = _this_monday()
    client._client.post.return_value.text = _week_html(monday, LESSON_1, LESSON_2)

    result = await client.async_get_timetable_events(weeks_ahead=1)

    assert [l["subject"] for l in result] == ["Historia", "Matematyka"]
    assert result[0]["struck"] is False
    assert result[0]["teacher_and_classroom"] == "Nauczyciel B"
    url = client._client.post.call_args.args[0]
    assert url == client._client.TIMETABLE_URL
    assert client._client.post.call_args.kwargs["data"] == {
        "tydzien": f"{monday.isoformat()}_{(monday + timedelta(days=6)).isoformat()}"
    }
    assert client.take_partial() == set()


async def test_client_marks_struck_only_lesson(hass, client):
    client._client.post.return_value.text = _week_html(_this_monday(), ONLY_STRUCK)
    result = await client.async_get_timetable_events(weeks_ahead=1)
    assert result[0]["subject"] == "Fizyka"
    assert result[0]["struck"] is True


async def test_parse_error_falls_back_to_library_and_flags_the_cycle(hass, client):
    monday = _this_monday()
    client._client.post.return_value.text = "<html>zmieniony layout</html>"
    library_week = [[
        LibraryPeriod("Matematyka / Historia", "", monday.isoformat(), "08:00", "08:45",
                      "Monday", {}, 1, None, None)
    ]]
    with patch(
        "custom_components.librus_apix.get_timetable", return_value=library_week
    ) as fallback:
        result = await client.async_get_timetable_events(weeks_ahead=1)

    fallback.assert_called_once()
    assert client._client.post.call_count == 1  # bez drugiego zapytania
    assert result[0]["subject"] == "Matematyka / Historia"
    assert result[0]["struck"] is False  # biblioteka nie zna przekreslen
    # Cykl z fallbackiem nie wysyla zdarzen: dziedzina jest "czesciowa".
    assert client.take_partial() == {"timetable"}
    assert client.take_partial() == set()


async def test_token_error_is_not_a_parser_failure(hass, client):
    client._client.post.return_value.text = (
        '<html><body><h2 class="inside">Brak dostępu</h2></body></html>'
    )
    with (
        patch("custom_components.librus_apix.get_timetable") as fallback,
        patch.object(client, "_reset_auth"),
        patch.object(client, "async_authenticate", side_effect=RuntimeError("stop")),
    ):
        await client.async_get_timetable_events(weeks_ahead=1)
    fallback.assert_not_called()


async def test_network_error_is_not_a_parser_failure(hass, client):
    import requests

    client._client.post.side_effect = requests.exceptions.InvalidJSONError("zly")
    with patch("custom_components.librus_apix.get_timetable") as fallback:
        assert await client.async_get_timetable_events(weeks_ahead=1) is None
    fallback.assert_not_called()


async def test_fallback_flag_resets_on_next_clean_cycle(hass, client):
    monday = _this_monday()
    client._client.post.return_value.text = "<html>x</html>"
    with patch("custom_components.librus_apix.get_timetable", return_value=[[]] * 7):
        await client.async_get_timetable_events(weeks_ahead=1)
    assert client.take_partial() == {"timetable"}

    client._client.post.return_value.text = _week_html(monday, GROUPS)
    await client.async_get_timetable_events(weeks_ahead=1)
    assert client.take_partial() == set()


async def test_fallback_replays_the_fetched_response_to_the_real_library(hass, client):
    """Biblioteka dostaje te sama odpowiedz (bez drugiego POST)."""
    html = _week_html(_this_monday(), LESSON_1)
    client._client.post.return_value.text = html
    with patch(
        "custom_components.librus_apix.parse_week", side_effect=ParseError("x")
    ):
        result = await client.async_get_timetable_events(weeks_ahead=1)
    assert client._client.post.call_count == 1
    assert result[0]["subject"] == "Matematyka / Historia"  # parser biblioteki
    assert client.take_partial() == {"timetable"}


def test_unchanged_lesson_does_not_inherit_the_tooltip_of_a_struck_entry():
    """Sonda: wpis przekreslony ma podpowiedz, biezacy wpis nie ma swojej."""
    cell = (
        "<s></s>"
        + _tooltip(1, 2, "Matematyka", "Nauczyciel A", "110")
        + "<s>" + _entry("Matematyka", "Nauczyciel A") + "</s>"
        + _entry("Historia", "Nauczyciel B")
    )
    (lesson,) = _monday(cell)
    assert lesson.subject == "Historia"
    assert lesson.struck is False
    assert lesson.info == {}  # bez "przesuniecia" po przekreslonym wpisie


def test_struck_only_cell_keeps_its_own_tooltip_via_the_fallback_anchor():
    cell = (
        "<s></s>" + _tooltip(3, 7, "Fizyka", "C", "12") + "<br/>"
        + "<s>" + _entry("Fizyka", "C") + "</s>"
    )
    (lesson,) = _monday(cell)
    assert lesson.struck is True
    assert "przesunięcie" in lesson.info


async def test_take_fallback_reports_and_clears(hass, client):
    client._client.post.return_value.text = "<html>x</html>"
    with patch("custom_components.librus_apix.get_timetable", return_value=[[]] * 7):
        await client.async_get_timetable_events(weeks_ahead=1)
    assert client.take_fallback() == {"timetable"}
    assert client.take_fallback() == set()
