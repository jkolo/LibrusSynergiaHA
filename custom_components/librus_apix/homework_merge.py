"""Scalanie zadan domowych z listy HTML z lista gateway API (czysta funkcja).

Lista HTML (`get_homework`) daje okno [dzis, dzis+30 dni], gateway
(`HomeWorkAssignments`) dokłada tresc zadania. Pozycje lacza sie po
identyfikatorze zadania: segment `onclick` z HTML (`href`) i `Id` z gateway,
oba jako `str(int(...))`.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

SOURCE_GATEWAY = "gateway"
SOURCE_HTML = "html"


def normalize_homework_id(value: Any) -> str | None:
    """Id zadania (segment `onclick` z HTML albo `Id` z gateway) jako `str(int)`."""
    try:
        return str(int(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _in_window(due: str | None, today: date, days_ahead: int) -> bool:
    if not due:
        return False
    try:
        due_date = date.fromisoformat(due)
    except ValueError:
        return False
    return today <= due_date <= today + timedelta(days=days_ahead)


def merge_homework(
    html: list[dict[str, Any]],
    gateway: list[dict[str, Any]] | None,
    today: date,
    previous: list[dict[str, Any]] | None = None,
    days_ahead: int = 30,
) -> tuple[list[dict[str, Any]], dict[str, int] | None]:
    """Zwroc (lista zadan, statystyka) — statystyka to same liczniki, bez tresci.

    - Kazda pozycja HTML dostaje `id` (znormalizowany `href`, o ile da sie go
      odczytac) i `source`: "gateway" gdy znalazla pare (wtedy tez `content`),
      inaczej "html".
    - Pozycje gateway bez pary w HTML trafiaja na liste tylko gdy termin jest
      w oknie [dzis, dzis+days_ahead]; reszta jest pomijana.
    - `gateway is None` (blad, wylaczony kanal): same pozycje HTML, ale tresc
      (i pozycje tylko-z-gateway) zostaja z poprzedniego cyklu `previous`, zeby
      encje nie migotaly. Statystyka to wtedy None.
    """
    gateway_by_id = {g["id"]: g for g in gateway or [] if g.get("id")}
    previous_by_id = {
        h["id"]: h for h in previous or [] if h.get("id") and h.get("source") == SOURCE_GATEWAY
    }

    merged: list[dict[str, Any]] = []
    html_ids: set[str] = set()
    matched = html_only = 0
    for item in html:
        entry = dict(item)
        hw_id = normalize_homework_id(item.get("href"))
        if hw_id is not None:
            entry["id"] = hw_id
            html_ids.add(hw_id)
        source_item = gateway_by_id.get(hw_id) if gateway is not None else previous_by_id.get(hw_id)
        if source_item is not None and "content" in source_item:
            entry["content"] = source_item["content"]
            entry["source"] = SOURCE_GATEWAY
            matched += 1
        else:
            entry["source"] = SOURCE_HTML
            html_only += 1
        merged.append(entry)

    gateway_only = 0
    if gateway is not None:
        for g in gateway:
            if g["id"] in html_ids or not _in_window(g.get("due_date"), today, days_ahead):
                continue
            merged.append({
                "id": g["id"],
                "subject": g.get("subject", ""),
                "topic": g.get("topic", ""),
                "category": g.get("category", ""),
                "teacher": g.get("teacher", ""),
                "task_date": g.get("task_date", ""),
                "due_date": g["due_date"],
                "due_date_raw": g["due_date"],
                "href": g["id"],
                "content": g.get("content", ""),
                "source": SOURCE_GATEWAY,
            })
            gateway_only += 1
    else:
        for hw_id, old in previous_by_id.items():
            if hw_id in html_ids or not _in_window(old.get("due_date"), today, days_ahead):
                continue
            merged.append(dict(old))

    merged.sort(key=lambda h: (h.get("due_date") is None, h.get("due_date") or ""))
    stats = None
    if gateway is not None:
        stats = {
            "matched": matched,
            "gateway_only": gateway_only,
            "html_only": html_only,
            "unread": sum(1 for g in gateway if not g.get("read", True)),
        }
    return merged, stats
