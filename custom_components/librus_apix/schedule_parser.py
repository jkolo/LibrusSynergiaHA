"""Wlasny parser terminarza Librusa (zamiast `librus_apix.schedule`).

Poprawki wzgledem biblioteki:

- numer lekcji nie jest brany z godziny: "Czas: 08:55 - 10:35" dawalo lekcje 8,
- godziny wpisu trafiaja do `hour` i `hour_to`; wiersz "Czas:"/"Godziny:" nie jest
  przedmiotem,
- odnosniki w komorce (przycisk "Dolacz") nie sa przedmiotem ani tekstem wpisu;
  pierwszy adres `http` trafia do `link`,
- podpowiedz z `<br>` (nie tylko `<br />`) jest dzielona na pola,
- wieloliniowy `Opis` zostaje w calosci (kolejne linie i obce klucze po `Opis`
  doklejamy do `Opis`; biblioteka daje im wartosc "unknown"),
- przedmiot zastepstwa bierzemy z konca tytulu ("... na lekcji nr: 4 (wf)").

Parser jest czysty (HTML -> dane). Blad struktury strony to `ParseError`;
`TokenError` ("Brak dostepu") przechodzi bez zmian.

Ported from procaktomasz/LibrusSynergiaHA 3cd3d74, 91c732d, 10bcfef, 76ce702 (MIT).
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, DefaultDict

from bs4 import BeautifulSoup, NavigableString
from librus_apix.exceptions import ParseError
from librus_apix.helpers import no_access_check
from librus_apix.schedule import Event as _LibraryEvent

_TIME_RE = re.compile(r"\b([0-2]?\d:[0-5]\d)\b")
# Wiersz z samymi godzinami wpisu (nie jest przedmiotem).
_TIME_ROW_RE = re.compile(r"^\s*(czas|godziny)\s*:", re.IGNORECASE)
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG_RE = re.compile(r"</?(?:b|strong|i|em)\s*>", re.IGNORECASE)
# "Nr lekcji: 3", "na lekcji nr: 4", "lekcji nr 7"; golego "nr 12" ("Sala nr 12")
# nie traktujemy jak lekcji. Na koniec forma z dwukropkiem jak w bibliotece.
_LESSON_NUMBER_RES = (
    re.compile(r"\bnr\s+lekcji\s*:?\s*(\d{1,2})\b", re.IGNORECASE),
    re.compile(r"\blekcji\s+nr\s*:?\s*(\d{1,2})\b", re.IGNORECASE),
    re.compile(r":\s?(\d{1,2})\b"),
)
_SUBSTITUTION_SUBJECT_RE = re.compile(
    r"na lekcji nr:?\s*\d+\s*\((.+)\)\s*$", re.IGNORECASE
)

_UNKNOWN = "unknown"
_DEFAULT_TITLE = "Nauczyciel: unknown<br />Opis: unknown"
# Po `Opis` tylko ten klucz zaczyna nowe pole (Librus dopisuje go na koncu
# tooltipu); kazda inna linia — takze "Typ: ...", "Zbiorka 7:30", "https://..."
# — nalezy do wieloliniowego opisu i zostaje w oryginale.
_AFTER_OPIS_KEY = "Data dodania"
_FIELD_KEYS = ("Data dodania", "Nauczyciel", "Przedmiot", "Kategoria", "Typ", "Opis")


@dataclass
class ScheduleEvent(_LibraryEvent):
    """`librus_apix.schedule.Event` + koniec godzin wpisu i adres spotkania."""

    hour_to: str = ""
    link: str = ""


def fold_lines(lines: Iterable[str]) -> dict[str, str]:
    """Surowe linie tooltipu -> slownik szczegolow wpisu.

    Pola "klucz: wartosc"; wartosc "unknown" (brak tresci) jest pomijana. Linie
    po `Opis` (takze bez dwukropka) dopisujemy do `Opis` bez zmian, dopoki nie
    trafi sie `Data dodania`. `Opis: unknown` z kolejna linia daje `Opis`
    z tej linii.
    """
    details: dict[str, str] = {}
    in_opis = False
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if in_opis and not (sep and key == _AFTER_OPIS_KEY):
            details["Opis"] = f"{details['Opis']}\n{line}" if details.get("Opis") else line
            continue
        in_opis = False
        if not sep:
            continue  # etykieta bez tresci poza opisem
        if key == "Opis":
            in_opis = True
        if value and value.lower() != _UNKNOWN:
            details[key] = value
    return details


def clean_details(data: Any) -> dict[str, str]:
    """`Event.data` (takze z biblioteki, sciezka awaryjna) -> czyste szczegoly.

    Biblioteka rozbija linie tooltipu po pierwszym dwukropku, a linie bez
    dwukropka dostaja "unknown"; odbudowujemy je w linie. Jest idempotentna
    na wyniku `fold_lines`.
    """
    if not isinstance(data, dict):
        return {}
    lines: list[str] = []
    for key, value in data.items():
        # "unknown" przy znanym kluczu = brak tresci; przy obcym = linia bez dwukropka.
        text = key if str(value) == _UNKNOWN and key not in _FIELD_KEYS else f"{key}: {value}"
        lines.extend(text.split("\n"))
    return fold_lines(lines)


def _title_lines(title: str) -> list[str]:
    return [
        line.replace("\xa0", " ")
        for line in _BR_RE.split(_TAG_RE.sub("", title))
    ]


def lesson_number(text: str) -> int | str:
    """Numer lekcji z tekstu wpisu ("Nr lekcji: 3", "na lekcji nr: 4"), nie z godziny."""
    without_times = _TIME_RE.sub(" ", text)
    for pattern in _LESSON_NUMBER_RES:
        if match := pattern.search(without_times):
            return int(match.group(1))
    return _UNKNOWN


def substitution_subject(subject: str | None, title: str | None) -> str:
    """Przedmiot wpisu; dla zastepstwa (przedmiot == tytul) nazwa z konca tytulu.

    Zastepstwa nie maja osobnego przedmiotu — biblioteka powtarza tytul
    ("Zastepstwo z X na lekcji nr: 4 (wychowanie fizyczne)"). Pozostale wpisy
    (np. dni wolne) zostaja bez zmian.
    """
    subject = (subject or "").strip()
    title = (title or "").strip()
    if subject == title and (match := _SUBSTITUTION_SUBJECT_RE.search(title)):
        return match.group(1).strip()
    return subject


def parse_month(html: str) -> DefaultDict[int, list[ScheduleEvent]]:
    """Terminarz miesiaca: dzien miesiaca -> lista wpisow.

    Raises:
        TokenError: strona "Brak dostepu" (wygasla sesja).
        ParseError: nieoczekiwana struktura strony.
    """
    soup = no_access_check(BeautifulSoup(html, "lxml"))
    days = soup.find_all("div", attrs={"class": "kalendarz-dzien"})
    if len(days) < 1:
        raise ParseError("Error in parsing days of the schedule.")
    schedule: DefaultDict[int, list[ScheduleEvent]] = defaultdict(list)
    try:
        for day in days:
            number = day.find("div", attrs={"class": "kalendarz-numer-dnia"})
            try:
                day_number = int(number.text)
            except (AttributeError, ValueError) as err:
                raise ParseError("Error while parsing day number") from err
            for row in day.find_all("tr"):
                td = row.find("td")
                if td is None or isinstance(td, NavigableString):
                    continue
                schedule[day_number].append(_parse_entry(td, day_number))
    except (IndexError, KeyError, AttributeError, TypeError) as err:
        raise ParseError(f"Error in parsing schedule structure: {err!r}") from err
    return schedule


def _parse_entry(td: Any, day_number: int) -> ScheduleEvent:
    tooltip = td.attrs.get("title", _DEFAULT_TITLE)
    details = fold_lines(_title_lines(tooltip))

    # Odnosniki (spotkanie online, "Dolacz"): adres zapamietujemy, z tekstu usuwamy.
    link = ""
    for anchor in td.find_all("a"):
        address = anchor.attrs.get("href", "")
        if not link and address.startswith("http"):
            link = address
        anchor.extract()

    subject = ""
    span = td.find("span")
    if span is not None:
        subject = span.text.strip()
        span.extract()

    delimiter = "###"
    for line in td.select("br"):
        line.replace_with(delimiter)
    text = td.text.replace("\xa0", " ")
    lines = text.replace(", ", "").replace("\n", "").strip().split(delimiter)
    if span is None:
        subject = "" if _TIME_ROW_RE.match(lines[0]) else lines[0]
    title = lines[1] if len(lines) >= 2 else lines[0]

    times = _TIME_RE.findall(text)
    onclick = td.attrs.get("onclick", "'")
    parts = onclick.split("'")[1].split("/") if "'" in onclick else []
    href = "/".join(parts[2:]) if len(parts) >= 2 else ""

    return ScheduleEvent(
        title,
        substitution_subject(subject, title),
        details,
        str(day_number),
        lesson_number(text),
        times[0] if times else _UNKNOWN,
        href,
        times[1] if len(times) > 1 else "",
        link,
    )
