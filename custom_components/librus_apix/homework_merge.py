"""Scalanie zadan domowych z listy HTML z lista gateway API (czysta funkcja).

Lista HTML (`get_homework`) daje okno [dzis, dzis+30 dni], gateway
(`HomeWorkAssignments`) dokłada tresc zadania. Pozycje lacza sie po
identyfikatorze zadania: segment `onclick` z HTML (`href`) i `Id` z gateway,
oba jako `str(int(...))`.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

class _GatewayBlocked:
    """Sentinel: modul zadan od nauczycieli zablokowany (brak dostepu, np. konto rodzica)."""

    def __repr__(self) -> str:
        return "GATEWAY_BLOCKED"


# Zwracany przez `async_get_homework_assignments` zamiast listy, gdy modul jest
# zablokowany (odrozniony od prawdziwie pustej listy `[]`).
GATEWAY_BLOCKED = _GatewayBlocked()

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


def _norm(text: Any) -> str:
    return str(text or "").strip().casefold()


def merge_homework(
    html: list[dict[str, Any]],
    gateway: list[dict[str, Any]] | _GatewayBlocked | None,
    today: date,
    previous: list[dict[str, Any]] | None = None,
    days_ahead: int = 30,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Zwroc (lista zadan, statystyka) — statystyka to same liczniki, bez tresci.

    `gateway`: lista (takze pusta) = gateway odpowiedzial; `None` albo
    `GATEWAY_BLOCKED` = nie odpowiedzial w tym cyklu.

    - Kazda pozycja HTML dostaje `id` (znormalizowany `href`, o ile da sie go
      odczytac) i `source`: "gateway" gdy znalazla pare (wtedy tez `content`),
      inaczej "html".
    - Pozycje gateway bez pary w HTML (`gateway_only: True`) dodajemy tylko, gdy
      identyfikatory sa w tym cyklu *zgodne* (dopasowano >= 1 pozycje, albo lista
      HTML jest pusta, a poprzedni cykl mial dopasowanie), termin jest w oknie
      [dzis, dzis+days_ahead] i HTML nie ma pozycji z tym samym (termin, przedmiot)
      ani (termin, temat). Gdy obie listy sa niepuste, a dopasowan brak, id sie nie
      zgadzaja: zostaje sam HTML (`stats["aligned"] is False`).
    - Gateway bez odpowiedzi: pozycje HTML, tresc z poprzedniego cyklu dla
      dopasowanych id oraz pozycje `gateway_only` z poprzedniego cyklu (nadal w
      oknie) — zeby encje i zbior widzianych nie migotaly. Statystyka to None.
    """
    answered = isinstance(gateway, list)
    gateway_by_id: dict[str, dict[str, Any]] = {}
    if answered:
        for g in gateway:
            if g.get("id"):
                gateway_by_id.setdefault(g["id"], g)
    prev_items = previous or []
    previous_by_id = {
        h["id"]: h for h in prev_items if h.get("id") and h.get("source") == SOURCE_GATEWAY
    }
    previous_matched = any(
        h.get("source") == SOURCE_GATEWAY and not h.get("gateway_only") for h in prev_items
    )

    merged: list[dict[str, Any]] = []
    html_ids: set[str] = set()
    matched = html_only = 0
    for item in html:
        entry = dict(item)
        hw_id = normalize_homework_id(item.get("href"))
        if hw_id is not None:
            entry["id"] = hw_id
            html_ids.add(hw_id)
        source_item = (
            gateway_by_id.get(hw_id) if answered else previous_by_id.get(hw_id)
        ) if hw_id is not None else None
        if source_item is not None and "content" in source_item:
            entry["content"] = source_item["content"]
            entry["source"] = SOURCE_GATEWAY
            matched += 1
        else:
            entry["source"] = SOURCE_HTML
            html_only += 1
        merged.append(entry)

    gateway_only = 0
    aligned = True
    if answered:
        aligned = matched >= 1 or not gateway_by_id or (not html and previous_matched)
        if aligned:
            taken = {(_norm(h.get("due_date")), _norm(h.get("subject"))) for h in html}
            taken |= {(_norm(h.get("due_date")), _norm(h.get("topic"))) for h in html}
            for g in gateway_by_id.values():
                if g["id"] in html_ids or not _in_window(g.get("due_date"), today, days_ahead):
                    continue
                due = _norm(g.get("due_date"))
                if (due, _norm(g.get("subject"))) in taken or (due, _norm(g.get("topic"))) in taken:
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
                    "gateway_only": True,
                })
                gateway_only += 1
    else:
        for old in prev_items:
            if (
                old.get("gateway_only")
                and old.get("id") not in html_ids
                and _in_window(old.get("due_date"), today, days_ahead)
            ):
                merged.append(dict(old))

    merged.sort(key=lambda h: (h.get("due_date") is None, h.get("due_date") or ""))
    stats = None
    if answered:
        stats = {
            "matched": matched,
            "gateway_only": gateway_only,
            "html_only": html_only,
            "unread": sum(1 for g in gateway_by_id.values() if not g.get("read", True)),
            "aligned": aligned,
        }
    return merged, stats
