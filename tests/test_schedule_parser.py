"""Parser terminarza: godziny od-do, link, wieloliniowy Opis, zastepstwa.

Wpisy w formacie z Librusa (#64, #60, #53), dane zanonimizowane. Ported from
procaktomasz/LibrusSynergiaHA 3cd3d74, 91c732d, 10bcfef, 76ce702 (MIT).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from librus_apix.exceptions import ParseError, TokenError
from librus_apix.schedule import get_schedule as library_get_schedule

from custom_components.librus_apix.schedule_parser import (
    clean_details,
    lesson_number,
    parse_month,
    substitution_subject,
)

# Wpis z #64: spotkanie online z przyciskiem "Dolacz"
MEETING = (
    '<td class="no-border-left no-border-right" '
    'title="Nauczyciel: Kowalska Ewa&lt;br&gt;Opis: Mission X - spotkanie z ekspertem.&lt;br&gt;'
    'Data dodania: 2026-11-27 10:16:13" '
    "onclick=\"location.href='/terminarz/szczegoly/7623657'\">Czas: 08:55&nbsp;-&nbsp;10:35"
    '<a href="https://liblink.pl/abc" target="_blank" onclick="event.stopPropagation();">'
    '<img src="/assets/img/terminarz/video.png" class="right"></a><br>Spotkanie / lekcja online<br>4c SP'
    '<a href="https://liblink.pl/abc" target="_blank" onclick="event.stopPropagation()">'
    '<span class="right">Dołącz</span></a></td>'
)
# Nieobecnosc nauczyciela z godzinami (#60)
ABSENCE = (
    "<td title=\"Nauczyciel: unknown<br />Opis: unknown\" "
    "onclick=\"location.href='/terminarz/szczegoly_wolne/1439902'\">"
    "Nieobecność:<br />Nauczyciel: Nowak Jan<br />Godziny: 08:00 do 09:35</td>"
)
EXAM = (
    "<td title=\"Nauczyciel: Kowalska Anna<br />Opis: Dzial 1\" "
    "onclick=\"location.href='/terminarz/szczegoly/7'\">Nr lekcji: 3<br /><span>Fizyka</span><br />sprawdzian</td>"
)
SUBSTITUTION = "<td>Zastępstwo z Nowak Jan na lekcji nr: 4 (wychowanie fizyczne)</td>"
# Opis na kilka linii, tooltip z <br> (nie <br />)
MULTILINE = (
    '<td title="Nauczyciel: Nowak Jan&lt;br&gt;Opis: Zakres sprawdzianu&lt;br&gt;'
    'Rozdzial 3 i 4&lt;br&gt;Str: 86-92&lt;br&gt;Data dodania: 2026-11-27 10:16:13" '
    "onclick=\"location.href='/terminarz/szczegoly/9'\">Nr lekcji: 2<br /><span>Historia</span><br />sprawdzian</td>"
)


def _html(*cells, day=28):
    rows = "".join(f"<tr>{c}</tr>" for c in cells)
    return (
        f'<html><body><div class="kalendarz-dzien"><div class="kalendarz-numer-dnia">{day}</div>'
        f"<table>{rows}</table></div></body></html>"
    )


def _events(*cells):
    return parse_month(_html(*cells))[28]


def test_online_meeting_has_hours_link_and_no_fake_lesson_number():
    (ev,) = _events(MEETING)
    assert ev.number == "unknown"
    assert (ev.hour, ev.hour_to) == ("08:55", "10:35")
    assert ev.subject == ""  # ani wiersz "Czas:", ani przycisk "Dolacz"
    assert ev.title == "Spotkanie / lekcja online"
    assert ev.link == "https://liblink.pl/abc"
    assert ev.href == "szczegoly/7623657"
    assert ev.data["Nauczyciel"] == "Kowalska Ewa"
    assert ev.data["Opis"] == "Mission X - spotkanie z ekspertem."


def test_library_takes_the_lesson_number_from_the_hour():
    """Dowod bledu biblioteki: "Czas: 08:55" -> lekcja 8, "Dolacz" -> przedmiot."""
    client = SimpleNamespace(
        SCHEDULE_URL="x", post=lambda url, data: SimpleNamespace(text=_html(MEETING))
    )
    lib = library_get_schedule(client, "11", "2026")[28][0]
    assert lib.number == 8
    assert lib.subject == "Dołącz"


def test_teacher_absence_with_hours():
    (ev,) = _events(ABSENCE)
    assert ev.number == "unknown"
    assert (ev.hour, ev.hour_to) == ("08:00", "09:35")
    assert ev.href == "szczegoly_wolne/1439902"
    assert ev.subject == "Nieobecność:"
    assert ev.title == "Nauczyciel: Nowak Jan"


def test_plain_exam_entry_keeps_library_behaviour():
    (ev,) = _events(EXAM)
    assert ev.number == 3
    assert (ev.hour, ev.hour_to) == ("unknown", "")
    assert ev.subject == "Fizyka"
    assert ev.link == ""
    assert ev.data == {"Nauczyciel": "Kowalska Anna", "Opis": "Dzial 1"}


def test_substitution_subject_comes_from_the_title():
    (ev,) = _events(SUBSTITUTION)
    assert ev.number == 4
    assert ev.title == "Zastępstwo z Nowak Jan na lekcji nr: 4 (wychowanie fizyczne)"
    assert ev.subject == "wychowanie fizyczne"
    assert ev.data == {}  # domyslny tytul to same "unknown"


def test_multiline_description_is_kept_in_full():
    (ev,) = _events(MULTILINE)
    assert ev.data == {
        "Nauczyciel": "Nowak Jan",
        "Opis": "Zakres sprawdzianu\nRozdzial 3 i 4\nStr: 86-92",
        "Data dodania": "2026-11-27 10:16:13",
    }
    assert ev.number == 2


def test_plain_entries_match_the_library():
    html = _html(EXAM)
    client = SimpleNamespace(SCHEDULE_URL="x", post=lambda url, data: SimpleNamespace(text=html))
    ours = parse_month(html)[28][0]
    theirs = library_get_schedule(client, "11", "2026")[28][0]
    assert (ours.title, ours.subject, ours.data, ours.day, ours.number, ours.hour, ours.href) == (
        theirs.title, theirs.subject, theirs.data, theirs.day, theirs.number, theirs.hour, theirs.href
    )


def test_no_days_is_parse_error():
    with pytest.raises(ParseError):
        parse_month("<html><body>nic</body></html>")


def test_bad_day_number_is_parse_error():
    html = '<html><body><div class="kalendarz-dzien"><div class="kalendarz-numer-dnia">x</div></div></body></html>'
    with pytest.raises(ParseError):
        parse_month(html)


def test_no_access_page_raises_token_error():
    with pytest.raises(TokenError):
        parse_month('<html><body><h2 class="inside">Brak dostępu</h2></body></html>')


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Nr lekcji: 3", 3),
        ("Zastępstwo z Nowak Jan na lekcji nr: 4 (wf)", 4),
        ("Przesunięcie na lekcji nr 7 (Historia)", 7),
        ("Czas: 08:55 - 10:35", "unknown"),
        ("Godziny: 08:00 do 09:35", "unknown"),
        ("Czas: 08:55 - 10:35 Nr lekcji: 2", 2),
        ("Spotkanie / lekcja online 4c SP", "unknown"),
    ],
)
def test_lesson_number(text, expected):
    assert lesson_number(text) == expected


@pytest.mark.parametrize(
    ("subject", "title", "expected"),
    [
        ("Zastępstwo z A na lekcji nr: 4 (wychowanie fizyczne)",) * 2 + ("wychowanie fizyczne",),
        ("X na lekcji nr 6 (Biologia)",) * 2 + ("Biologia",),
        ("Przerwa swiateczna: SP", "Przerwa swiateczna: SP", "Przerwa swiateczna: SP"),
        ("Fizyka", "sprawdzian", "Fizyka"),
        (None, None, ""),
    ],
)
def test_substitution_subject(subject, title, expected):
    assert substitution_subject(subject, title) == expected


def test_clean_details_handles_library_unknown_placeholders():
    # Tak biblioteka rozbija wieloliniowy Opis: kolejne linie dostaja "unknown".
    assert clean_details({
        "Nauczyciel": "Nowak Jan", "Opis": "Materialy", "Olowek, kredki": "unknown", "Str": "86",
    }) == {"Nauczyciel": "Nowak Jan", "Opis": "Materialy\nOlowek, kredki\nStr: 86"}
    assert clean_details({"Nauczyciel": "unknown", "Opis": "unknown"}) == {}
    assert clean_details({"Nauczyciel": "Nowak Jan", "Opis": "unknown"}) == {"Nauczyciel": "Nowak Jan"}
    assert clean_details({"Nauczyciel": "unknown", "Opis": "Dzial 2"}) == {"Opis": "Dzial 2"}
    assert clean_details(None) == {}


def test_clean_details_is_idempotent():
    once = clean_details({"Nauczyciel": "N", "Opis": "a", "b": "unknown", "Data dodania": "d"})
    assert clean_details(once) == once


# ---------------------------------------------------------------------------
# Wpiecie w LibrusApiClient
# ---------------------------------------------------------------------------

from datetime import date  # noqa: E402
from unittest.mock import MagicMock, patch  # noqa: E402

from librus_apix.schedule import Event as LibraryEvent  # noqa: E402

from custom_components.librus_apix import LibrusApiClient  # noqa: E402


@pytest.fixture
def client():
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._client.SCHEDULE_URL = "https://synergia.librus.pl/terminarz/"
    c._token = "fake"
    with patch.object(c, "_apply_headers"), patch("custom_components.librus_apix.time.sleep"):
        yield c


def _day_html(*cells) -> str:
    return _html(*cells, day=date.today().day)


async def test_client_exposes_hours_link_and_multiline_description(hass, client):
    client._client.post.return_value.text = _day_html(MEETING, MULTILINE, SUBSTITUTION)

    result = await client.async_get_schedule_events(months_ahead=1, only_exams=False)

    by_title = {e["title"]: e for e in result}
    meeting = by_title["Spotkanie / lekcja online"]
    assert (meeting["hour"], meeting["hour_to"]) == ("08:55", "10:35")
    assert meeting["link"] == "https://liblink.pl/abc"
    assert meeting["lesson_number"] == "unknown"
    assert meeting["subject"] == ""
    multiline = next(e for e in result if e["subject"] == "Historia")
    assert multiline["description"] == "Zakres sprawdzianu\nRozdzial 3 i 4\nStr: 86-92"
    assert multiline["lesson_number"] == 2
    substitution = by_title["Zastępstwo z Nowak Jan na lekcji nr: 4 (wychowanie fizyczne)"]
    assert substitution["subject"] == "wychowanie fizyczne"
    assert substitution["details"] == {}
    assert client.take_partial() == set()


async def test_client_posts_year_and_month(hass, client):
    client._client.post.return_value.text = _day_html(EXAM)
    await client.async_get_schedule_events(months_ahead=1, only_exams=False)
    today = date.today()
    assert client._client.post.call_args.kwargs["data"] == {
        "rok": str(today.year), "miesiac": str(today.month)
    }


async def test_parse_error_falls_back_to_library_normalised_and_flags(hass, client):
    today = date.today()
    client._client.post.return_value.text = "<html>zmieniony layout</html>"
    library_event = LibraryEvent(
        title="sprawdzian", subject="Historia",
        data={"Nauczyciel": "Nowak Jan", "Opis": "Zakres", "Rozdzial 3": "unknown", "Str": "86"},
        day=str(today.day), number=2, hour="unknown", href="szczegoly/9",
    )
    substitution = LibraryEvent(
        title="Zastępstwo z A na lekcji nr: 4 (Biologia)",
        subject="Zastępstwo z A na lekcji nr: 4 (Biologia)",
        data={"Nauczyciel": "unknown", "Opis": "unknown"},
        day=str(today.day), number=4, hour="unknown", href="",
    )
    with patch(
        "custom_components.librus_apix.get_schedule",
        return_value={today.day: [library_event, substitution]},
    ) as fallback:
        result = await client.async_get_schedule_events(months_ahead=1, only_exams=False)

    fallback.assert_called_once()
    by_title = {e["title"]: e for e in result}
    assert by_title["sprawdzian"]["description"] == "Zakres\nRozdzial 3\nStr: 86"
    assert by_title["Zastępstwo z A na lekcji nr: 4 (Biologia)"]["subject"] == "Biologia"
    assert by_title["sprawdzian"]["hour_to"] == ""
    assert client.take_partial() == {"schedule"}


async def test_token_error_does_not_trigger_the_fallback(hass, client):
    client._client.post.return_value.text = (
        '<html><body><h2 class="inside">Brak dostępu</h2></body></html>'
    )
    with (
        patch("custom_components.librus_apix.get_schedule") as fallback,
        patch.object(client, "_reset_auth"),
        patch.object(client, "async_authenticate", side_effect=RuntimeError("stop")),
    ):
        await client.async_get_schedule_events(months_ahead=1, only_exams=False)
    fallback.assert_not_called()


# ---------------------------------------------------------------------------
# Wieloliniowy Opis: linie zostaja w oryginale
# ---------------------------------------------------------------------------


def _tooltip_event(title: str):
    cell = (
        f'<td title="{title}" onclick="location.href=\'/terminarz/szczegoly/5\'">'
        "Nr lekcji: 2<br /><span>Historia</span></td>"
    )
    return _events(cell)[0]


def test_opis_keeps_continuation_lines_raw():
    ev = _tooltip_event(
        "Nauczyciel: Nowak Jan&lt;br&gt;Opis: Wyjazd&lt;br&gt;Zbiorka 7:30 pod szkola"
        "&lt;br&gt;Mapa: https://maps.example/x?a=1&lt;br&gt;Data dodania: 2026-11-27 10:16:13"
    )
    assert ev.data["Opis"] == "Wyjazd\nZbiorka 7:30 pod szkola\nMapa: https://maps.example/x?a=1"
    assert ev.data["Data dodania"] == "2026-11-27 10:16:13"


def test_opis_line_that_is_a_url_is_not_split_on_colon():
    ev = _tooltip_event("Opis: Zobacz&lt;br&gt;https://example.org/a")
    assert ev.data["Opis"] == "Zobacz\nhttps://example.org/a"


def test_known_keys_inside_opis_do_not_overwrite_real_fields():
    ev = _tooltip_event(
        "Nauczyciel: Nowak Jan&lt;br&gt;Typ: Sprawdzian&lt;br&gt;Opis: Zakres&lt;br&gt;"
        "Typ: kartkowka&lt;br&gt;Nauczyciel: ktos inny&lt;br&gt;Kategoria: x"
    )
    assert ev.data["Typ"] == "Sprawdzian"
    assert ev.data["Nauczyciel"] == "Nowak Jan"
    assert ev.data["Opis"] == "Zakres\nTyp: kartkowka\nNauczyciel: ktos inny\nKategoria: x"
    assert "Kategoria" not in ev.data


def test_opis_unknown_followed_by_a_line_keeps_the_line():
    ev = _tooltip_event("Nauczyciel: Nowak Jan&lt;br&gt;Opis: unknown&lt;br&gt;Przynies zeszyt")
    assert ev.data["Opis"] == "Przynies zeszyt"


def test_clean_details_library_path_does_not_let_keys_overwrite():
    assert clean_details({
        "Nauczyciel": "A", "Typ": "Sprawdzian", "Opis": "Zakres", "Typ ": "x",
    })["Typ"] == "Sprawdzian"
    got = clean_details({"Opis": "unknown", "Przynies zeszyt": "unknown", "Data dodania": "d"})
    assert got == {"Opis": "Przynies zeszyt", "Data dodania": "d"}


def test_sala_nr_is_not_a_lesson_number():
    assert lesson_number("Sala nr 12") == "unknown"
    assert lesson_number("Spotkanie w sali nr 5") == "unknown"
    assert lesson_number("Zastępstwo na lekcji nr 7 (wf)") == 7
    assert lesson_number("lekcji nr: 3") == 3


async def test_schedule_fallback_replays_the_fetched_response(hass, client):
    client._client.post.return_value.text = _day_html(EXAM)
    with patch("custom_components.librus_apix.parse_month", side_effect=ParseError("x")):
        result = await client.async_get_schedule_events(months_ahead=1, only_exams=False)
    assert client._client.post.call_count == 1
    assert result[0]["subject"] == "Fizyka"  # sparsowane przez biblioteke
    assert client.take_partial() == {"schedule"}
