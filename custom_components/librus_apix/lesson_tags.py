"""Tagi lekcji planu (zastepstwo, odwolanie, przesuniecie, dzien wolny).

Wspolne dla kalendarza planu (prefiks w summary) i zdarzenia
`new_timetable_change` (rodzaj zmiany).
"""

from __future__ import annotations

import unicodedata

# Klucze `info` z planu lekcji Librusa (tekst dymka) -> tag w summary.
# Kolejnosc = priorytet: dzien wolny > odwolane > przesuniecie > zastepstwo.
LESSON_INFO_TAGS = (
    ("dzien wolny", ("WOLNE", "🏖️")),
    ("odwolan", ("ODWOLANE", "❌")),
    ("przesuni", ("PRZESUNIETA", "↔️")),
    ("zastep", ("ZASTEPSTWO", "🔄")),
)
TAG_DAY_OFF = ("WOLNE", "🏖️")
TAG_CANCELLED = ("ODWOLANE", "❌")


def fold(text: str) -> str:
    """Male litery bez polskich znakow (ł -> l nie rozklada sie w NFKD)."""
    text = text.lower().replace("ł", "l")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def lesson_tag(
    info: dict, *, struck: bool = False, day_off: bool = False
) -> tuple[str, str] | None:
    """Tag lekcji: dzien wolny > przekreslona/odwolana > przesunieta > zastepstwo.

    `day_off` (dzien wolny z terminarza) i `struck` (lekcja przeniesiona stad,
    nic w zamian — komorka tylko z przekreslonym wpisem) wygrywaja z tekstem
    dymka: przekreslona komorka ma tez klucz "przesuniecie", a to odwolanie.
    """
    if day_off:
        return TAG_DAY_OFF
    keys = [fold(str(k)) for k in info]
    if any("dzien wolny" in k for k in keys):
        return TAG_DAY_OFF
    if struck:
        return TAG_CANCELLED
    for fragment, tag in LESSON_INFO_TAGS:
        if any(fragment in k for k in keys):
            return tag
    return None


# Kod tagu -> rodzaj zmiany w payloadzie `new_timetable_change`.
TAG_KINDS = {
    "WOLNE": "day_off",
    "ODWOLANE": "cancelled",
    "PRZESUNIETA": "lesson_shift",
    "ZASTEPSTWO": "substitution",
}
