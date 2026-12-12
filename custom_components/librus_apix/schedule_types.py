"""Klasyfikacja wpisow terminarza Librusa (czysta funkcja, bez Home Assistant).

`event_type` to kod angielski; `calendar.py` mapuje go na polski tag w summary
(`EVENT_TYPE_TAGS`), a karta terminarza na etykiete i ikone.

Kolejnosc regul (pierwsza pasujaca wygrywa):
`teacher_absence` > `day_off` > `cancelled` >
sprawdziany (`exam`, `quiz`, `class_test`, `assessment`, `essay_test`, `test`) >
`substitution` > `lesson_shift` >
`trip` > `parent_meeting` > `reading` > `other`.

Haystack = tytul + przedmiot + kategoria + typ (po `fold`, ASCII); `Opis` liczy
sie tylko dla lektur (Librus nie ma kategorii lektur — wpis "Inne." z opisem
"Lektury - ..."). Nauczyciel nie wchodzi do haystacka (nazwisko "Test").
Przypadki z forka procaktomasz/LibrusSynergiaHA (MIT) i LukMaverick#21.
"""
from __future__ import annotations

import re

_PL_ASCII = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")

# Kolejnosc typow sprawdzianow: tez porzadek regul klasyfikacji.
EXAM_TYPES = ("exam", "quiz", "class_test", "assessment", "essay_test", "test")

# Frazy, nie same rdzenie: "Sprawdzian dyrektorski", "Lektura na ferie" czy
# "Diagnoza przed przerwa swiateczna" to zwykle wpisy, nie dni wolne.
_DAY_OFF_KEYWORDS = (
    "dzien wolny",
    "wolne od zaj",
    "wolny od zaj",
    "dzien dyrektorsk",
)
# "Ferie ..." / "Przerwa swiateczna ..." tylko na poczatku tytulu (lub przedmiotu),
# oraz "ferie zimowe/letnie/swiateczne/wiosenne" gdziekolwiek.
_DAY_OFF_START_RE = re.compile(r"^\s*(?:ferie\b|przerwa swiateczna\b)")
_DAY_OFF_FERIE_RE = re.compile(r"\bferie (?:zimowe|letnie|swiateczne|wiosenne)\b")
# href zawierajacy "wolne" wskazuje na dzien wolny w terminarzu Librusa.
_DAY_OFF_HREF = ("szczegoly_wolne", "wolne")

_SHIFT_RE = re.compile(r"przesuni")
# Zastepstwo bez slowa "zastepstwo": "Jan Nowak na lekcji nr: 6 (WF)".
_ON_LESSON_RE = re.compile(r"\bna lekcji nr")
_TRIP_RE = re.compile(r"\bwycieczk|\bwyjscie\b|\bwyjazd")
_MEETING_RE = re.compile(r"\bzebran|\bwywiadowk")
_TEST_RE = re.compile(r"\btest\b")


def fold(text: str | None) -> str:
    """Male litery, polskie znaki na ASCII ("Kartkówka" -> "kartkowka")."""
    return (text or "").translate(_PL_ASCII).lower()


def is_day_off_type(event_type: str) -> bool:
    """Dzien wolny ucznia (nieobecnosc nauczyciela to nie dzien wolny)."""
    return event_type == "day_off"


def classify_event(
    *,
    title: str = "",
    subject: str = "",
    category: str = "",
    type_: str = "",
    description: str = "",
    href: str = "",
) -> str:
    """Kod rodzaju wpisu terminarza (patrz opis modulu)."""
    haystack = " ".join(fold(part) for part in (title, subject, category, type_))
    href_lower = (href or "").lower()

    if fold(subject).strip().startswith("nieobecnosc"):
        return "teacher_absence"
    if (
        any(keyword in haystack for keyword in _DAY_OFF_KEYWORDS)
        or _DAY_OFF_FERIE_RE.search(haystack)
        or _DAY_OFF_START_RE.search(fold(title))
        or _DAY_OFF_START_RE.search(fold(subject))
        or any(fragment in href_lower for fragment in _DAY_OFF_HREF)
    ):
        return "day_off"
    if "odwolan" in haystack:
        return "cancelled"
    if "sprawdzian" in haystack:
        return "exam"
    if "kartkow" in haystack:
        return "quiz"
    if "praca klasowa" in haystack or "klasowk" in haystack:
        return "class_test"
    if "praca kontrolna" in haystack:
        return "assessment"
    if "wypracowanie klasowe" in haystack:
        return "essay_test"
    if _TEST_RE.search(haystack):
        return "test"
    shifted = bool(_SHIFT_RE.search(haystack))
    if "zastepstw" in haystack or (_ON_LESSON_RE.search(haystack) and not shifted):
        return "substitution"
    if shifted:
        return "lesson_shift"
    if _TRIP_RE.search(haystack):
        return "trip"
    if _MEETING_RE.search(haystack):
        return "parent_meeting"
    if "lektur" in f"{haystack} {fold(description)}":
        # Opis sprawdzamy dopiero tutaj, zeby "Sprawdzian z lektury" zostal exam.
        return "reading"
    return "other"
