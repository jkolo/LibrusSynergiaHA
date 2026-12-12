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
_LESSON_NUMBER_RES = (
    re.compile(r"\bnr(?:\s+lekcji)?\s*:?\s*(\d{1,2})\b", re.IGNORECASE),
    re.compile(r":\s?(\d{1,2})\b"),
)
_SUBSTITUTION_SUBJECT_RE = re.compile(
    r"na lekcji nr:?\s*\d+\s*\((.+)\)\s*$", re.IGNORECASE
)

# Klucze tooltipu Librusa. Linie po `Opis` o innym kluczu (lub bez dwukropka)
# naleza do wieloliniowego opisu.
_KNOWN_KEYS = ("Data dodania", "Nauczyciel", "Przedmiot", "Kategoria", "Typ", "Opis")
_UNKNOWN = "unknown"
_DEFAULT_TITLE = "Nauczyciel: unknown<br />Opis: unknown"


@dataclass
class ScheduleEvent(_LibraryEvent):
    """`librus_apix.schedule.Event` + koniec godzin wpisu i adres spotkania."""

    hour_to: str = ""
    link: str = ""


def fold_details(pairs: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Pary (klucz, wartosc) tooltipu -> slownik szczegolow wpisu.

    Wartosc "unknown" (brak tresci w bibliotece) jest pomijana; linia bez
    dwukropka oraz linie "klucz: wartosc" o nieznanym kluczu po `Opis` dopisuja
    sie do `Opis`. Dziala tak samo dla par z naszego parsera i `Event.data`
    z biblioteki (sciezka awaryjna).
    """
    details: dict[str, str] = {}
    last_key: str | None = None
    for key, value in pairs:
        value = str(value)
        if key in _KNOWN_KEYS and value.strip().lower() == _UNKNOWN:
            last_key = None
        elif value == _UNKNOWN and last_key:
            details[last_key] += f"\n{key}"
        elif value == _UNKNOWN:
            continue
        elif last_key == "Opis" and key not in _KNOWN_KEYS:
            details[last_key] += f"\n{key}: {value}"
        else:
            details[key] = value
            last_key = key
    return details


def clean_details(data: Any) -> dict[str, str]:
    """`Event.data` (dowolny ksztalt, takze z biblioteki) -> czyste szczegoly."""
    if not isinstance(data, dict):
        return {}
    return fold_details((str(k), v) for k, v in data.items())


def _title_pairs(title: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for line in _BR_RE.split(_TAG_RE.sub("", title)):
        line = line.replace("\xa0", " ").strip()
        if not line:
            continue
        if ":" in line:
            key, value = line.split(":", 1)
            pairs.append((key.strip(), value.strip()))
        else:
            pairs.append((line, _UNKNOWN))
    return pairs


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
    details = fold_details(_title_pairs(tooltip))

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
