"""Wlasny parser planu lekcji Librusa (zamiast `librus_apix.timetable`).

Biblioteka skleja wpisy komorki ("Matematyka / Historia"), gdy lekcja zostala
przesunieta (jeden wpis jest przekreslony `<s>`), tnie tekst po kazdym myslniku
(przedmiot "zajecia praktyczno-techniczne" przecieka do pola nauczyciela/sali) i
pada na linii podpowiedzi bez ": " — wtedy ginie caly tydzien.

Tu licza sie tylko wpisy nieprzekreslone, kazdy z wlasna podpowiedzia. Gdy w
komorce sa wylacznie wpisy przekreslone (lekcja przeniesiona stad i nic w
zamian), zostaja one, a `Period.struck` = True.

Parser jest czysty (HTML -> dane): zapytanie robi wolajacy. Blad struktury
strony to `ParseError`; `TokenError` ("Brak dostepu") przechodzi bez zmian.

Ported from procaktomasz/LibrusSynergiaHA 7750538, 4ba8424, 18e2587 (MIT).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from bs4 import BeautifulSoup, Tag
from librus_apix.exceptions import ParseError
from librus_apix.helpers import no_access_check
from librus_apix.timetable import Period as _LibraryPeriod

_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_B_RE = re.compile(r"</?b>", re.IGNORECASE)
_LEADING_DASH_RE = re.compile(r"^\s*-\s*")


@dataclass
class Period(_LibraryPeriod):
    """`librus_apix.timetable.Period` + znacznik wpisu przekreslonego."""

    struck: bool = False


def week_param(monday: datetime) -> str:
    """Wartosc pola `tydzien` formularza planu: "<pon>_<niedz>"."""
    sunday = monday + timedelta(days=6)
    return f"{monday:%Y-%m-%d}_{sunday:%Y-%m-%d}"


def _tooltip_anchor(entry: Tag) -> Tag | None:
    """`<a>` z podpowiedzia stojace tuz przed wpisem (albo przed jego `<s>`)."""
    element = entry.parent if entry.parent is not None and entry.parent.name == "s" else entry
    previous = element.find_previous_sibling()
    if previous is not None and previous.name == "a":
        return previous
    return None


def _add_info(info: dict[str, Any], anchor: Tag | None) -> None:
    """Dopisz do `info` opis zmiany z podpowiedzi `<a>` (o ile ja zawiera)."""
    tooltip = anchor.select_one("div.center.plan-lekcji-info") if anchor is not None else None
    if tooltip is None:
        return
    fields: dict[str, str] = {}
    title = _B_RE.sub("", anchor.attrs.get("title", "")).replace("\xa0", " ")
    for line in _BR_RE.split(title):
        # Linia bez ": " (np. sama etykieta) nie jest para klucz-wartosc.
        if len(line.strip()) > 2 and ": " in line:
            key, value = line.split(": ", 1)
            fields[key.strip()] = value.strip()
    info.setdefault(tooltip.text.strip(), {
        "teacher_swap": fields.get("Nauczyciel", ""),
        "subject_swap": fields.get("Przedmiot", ""),
        "classroom_swap": fields.get("Sala", ""),
        "date_added": fields.get("Data dodania", ""),
    })


def _cell_info(cell: Tag, chosen: list[Tag], *, has_current: bool) -> dict[str, Any]:
    """Opis zmiany z podpowiedzi wybranych wpisow.

    Gdy przy zadnym wybranym wpisie nie ma podpowiedzi, a komorka ja ma (inny
    uklad HTML), opis bierze sie z pierwszego `<a>`, jak w bibliotece.
    """
    info: dict[str, Any] = {}
    for entry in chosen:
        _add_info(info, _tooltip_anchor(entry))
    if not info:
        # Gdy w komorce jest wpis biezacy, `<a>` stojace tuz przed `<s>` to
        # podpowiedz wpisu przekreslonego — niezmieniona lekcja nie dziedziczy
        # po niej znacznika przesuniecia.
        anchors = cell.select("a")
        if has_current:
            anchors = [
                a for a in anchors
                if (nxt := a.find_next_sibling()) is None or nxt.name != "s"
            ]
        _add_info(info, anchors[0] if anchors else None)
    # Etykieta bez podpowiedzi (np. samo "odwolane") — jak w bibliotece.
    for tooltip in cell.select("div.center.plan-lekcji-info"):
        if tooltip.find_parent("a") is None:
            info.setdefault(tooltip.text.strip(), "")
    return info


def _entry_subject_teacher(entry: Tag) -> tuple[str | None, str | None]:
    """(przedmiot, nauczyciel i sala) jednego wpisu `div.text`.

    Przedmiot to `<b>`; reszta tekstu bez wiodacego myslnika to nauczyciel —
    myslniki w nazwie przedmiotu ("praktyczno-techniczne") nie przeciekaja.
    """
    bold = entry.select_one("b")
    if bold is not None:
        subject = bold.text.strip()
        rest = _clean(entry.get_text().replace(bold.get_text(), "", 1))
        return subject, _LEADING_DASH_RE.sub("", rest).strip() or None
    # Bez `<b>` przedmiotu: jak biblioteka — za nauczyciela uchodzi to, co po pierwszym myslniku.
    parts = _clean(entry.text).split("-", 1)
    return None, parts[1].strip() if len(parts) == 2 else None


def _clean(text: str) -> str:
    return text.replace("\xa0", " ").replace("\n", "").replace("&nbsp", "").strip()


def parse_week(html: str) -> list[list[Period]]:
    """Plan na tydzien: 7 dni, w kazdym lista lekcji (po jednej na numer).

    Raises:
        TokenError: strona "Brak dostepu" (wygasla sesja).
        ParseError: nieoczekiwana struktura strony.
    """
    soup = no_access_check(BeautifulSoup(html, "lxml"))
    periods = soup.select("table.decorated.plan-lekcji > tr.line1")
    if len(periods) < 1:
        raise ParseError("Error in parsing timetable.")
    recess = soup.select("table.decorated.plan-lekcji > tr.line0")
    try:
        return _parse_rows(periods, recess)
    except (IndexError, KeyError, AttributeError, TypeError) as err:
        raise ParseError(f"Error in parsing timetable structure: {err!r}") from err


def _parse_rows(periods: list[Tag], recess: list[Tag]) -> list[list[Period]]:
    timetable: list[list[Period]] = []
    for weekday in range(7):
        timetable.append([])
        for index, row in enumerate(periods):
            recess_from = recess_to = None
            if index <= len(recess) - 1:
                center = recess[index].select_one("td.center")
                if center is None:
                    raise ParseError("Error while parsing timetable (center)")
                recess_from, recess_to = (
                    x.strip()
                    for x in center.text.replace("&nbsp;", "").strip().split("-", 1)
                )
            cell = row.select('td[id="timetableEntryBox"][class="line1"]')[weekday]
            number_cell = row.select_one('td[class="center"]')
            if number_cell is None:
                raise ParseError("Error while parsing lesson_number of period")
            lesson_number = int(number_cell.text)

            entries = cell.select("div.text")
            current = [e for e in entries if e.find_parent("s") is None]
            chosen = current or entries
            struck = bool(entries) and not current

            subjects: list[str] = []
            teachers: list[str] = []
            for entry in chosen:
                subject, teacher = _entry_subject_teacher(entry)
                if subject:
                    subjects.append(subject)
                if teacher:
                    teachers.append(teacher)

            date, date_from, date_to = (
                val for key, val in cell.attrs.items() if key.startswith("data")
            )
            timetable[weekday].append(Period(
                " / ".join(subjects),
                " / ".join(teachers),
                date,
                date_from,
                date_to,
                datetime.strptime(date, "%Y-%m-%d").strftime("%A"),
                _cell_info(cell, chosen, has_current=bool(current)),
                lesson_number,
                recess_from,
                recess_to,
                struck,
            ))
    return timetable
