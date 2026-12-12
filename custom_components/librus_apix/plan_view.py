"""Widoki planu lekcji dla sensorow: plan dzis/jutro i nastepna lekcja.

Czyste funkcje: (`coordinator.data["timetable"]`, "teraz") -> dane do encji.
Zadnych zapytan do Librusa; "teraz" podaje wolajacy (strefa HA).

Lekcja "odbywa sie", gdy nie jest przekreslona (`struck`), nie wypada w dzien
wolny (`day_off`) i nie ma tagu odwolania/dnia wolnego z `lesson_tags`.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from homeassistant.util import dt as dt_util

from .lesson_tags import TAG_CANCELLED, TAG_DAY_OFF, lesson_tag

TOPIC_MAX = 100
_ROOM_RE = re.compile(r"(?:\bs\.|\bsala)\s*([\w/.\-]+)", re.IGNORECASE)


def _tag(period: dict[str, Any]) -> tuple[str, str] | None:
    return lesson_tag(
        period.get("info") or {},
        struck=bool(period.get("struck")),
        day_off=bool(period.get("day_off")),
    )


def _held(period: dict[str, Any]) -> bool:
    return _tag(period) not in (TAG_CANCELLED, TAG_DAY_OFF)


def _bounds(period: dict[str, Any]) -> tuple[datetime, datetime] | None:
    """Poczatek i koniec lekcji (tz-aware, strefa HA); None gdy dane niepelne."""
    try:
        day = date.fromisoformat(period.get("date") or "")
        start = datetime.strptime(period.get("time_from") or "", "%H:%M").time()
        end = datetime.strptime(period.get("time_to") or "", "%H:%M").time()
    except ValueError:
        return None
    tz = dt_util.DEFAULT_TIME_ZONE
    return (
        datetime.combine(day, start, tzinfo=tz),
        datetime.combine(day, end, tzinfo=tz),
    )


def _room(period: dict[str, Any]) -> str | None:
    match = _ROOM_RE.search(period.get("teacher_and_classroom") or "")
    return match.group(1) if match else None


def _short(text: str | None) -> str | None:
    if not text:
        return None
    return text if len(text) <= TOPIC_MAX else text[: TOPIC_MAX - 1] + "…"


def _held_slots(
    timetable: list[dict[str, Any]] | None,
) -> list[tuple[datetime, datetime, dict[str, Any]]]:
    slots = []
    for period in timetable or []:
        bounds = _bounds(period)
        if bounds and _held(period):
            slots.append((bounds[0], bounds[1], period))
    slots.sort(key=lambda s: (s[0], s[1]))
    return slots


def _lesson_view(period: dict[str, Any]) -> dict[str, Any]:
    tag = _tag(period)
    return {
        "number": period.get("lesson_number"),
        "time_from": period.get("time_from"),
        "time_to": period.get("time_to"),
        "subject": period.get("subject"),
        "room": _room(period),
        "tag": tag[0] if tag else None,
        "topic": _short(period.get("topic")),
    }


def plan_day_view(
    timetable: list[dict[str, Any]] | None, now: datetime, *, offset: int
) -> dict[str, Any]:
    """Plan "dzis" (offset 0) albo "jutro" (offset 1).

    "Dzis" = dzis do konca ostatniej lekcji, potem najblizszy dzien z
    lekcjami; "jutro" = kolejny dzien z lekcjami po "dzis" (piatek ->
    poniedzialek). Dzien bez lekcji (same odwolane/wolne) sie nie liczy.
    Stan = liczba lekcji, ktore sie odbywaja; None, gdy plan nie obejmuje
    takiego dnia (poza pobranym zakresem). Lista `lessons` zawiera tez
    odwolane, z tagiem.
    """
    slots = _held_slots(timetable)
    last_end: dict[str, datetime] = {}
    for _, end, period in slots:
        day = period["date"]
        if day not in last_end or end > last_end[day]:
            last_end[day] = end
    today_iso = now.date().isoformat()
    days = sorted(
        d for d, end in last_end.items()
        if d > today_iso or (d == today_iso and end > now)
    )
    if offset >= len(days):
        return {"state": None, "date": None, "lessons": []}
    day = days[offset]
    periods = sorted(
        (p for p in timetable or [] if p.get("date") == day and _bounds(p)),
        key=lambda p: (_bounds(p)[0], p.get("lesson_number") or 0),
    )
    return {
        "state": sum(1 for p in periods if _held(p)),
        "date": day,
        "lessons": [_lesson_view(p) for p in periods],
    }


def next_lesson_view(
    timetable: list[dict[str, Any]] | None, now: datetime
) -> dict[str, Any]:
    """Trwajaca albo najblizsza lekcja, ktora sie odbywa."""
    for start, end, period in _held_slots(timetable):
        if end <= now:
            continue
        tag = _tag(period)
        return {
            "state": period.get("subject"),
            "starts_at": start.isoformat(),
            "ends_at": end.isoformat(),
            "room": _room(period),
            "in_progress": start <= now < end,
            "lesson_number": period.get("lesson_number"),
            "date": period.get("date"),
            "tag": tag[0] if tag else None,
        }
    return {
        "state": None, "starts_at": None, "ends_at": None, "room": None,
        "in_progress": False, "lesson_number": None, "date": None, "tag": None,
    }


def next_boundary(
    timetable: list[dict[str, Any]] | None, now: datetime
) -> datetime | None:
    """Najblizszy poczatek albo koniec lekcji po `now` (None: brak)."""
    points = [
        point
        for start, end, _ in _held_slots(timetable)
        for point in (start, end)
        if point > now
    ]
    return min(points) if points else None


