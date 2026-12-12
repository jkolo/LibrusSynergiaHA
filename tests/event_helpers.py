"""Pomocnik testow: ostatni zakolejkowany payload zdarzenia (lub None)."""

from __future__ import annotations

from typing import Any


def last_event(coordinator: Any, key: str) -> dict[str, Any] | None:
    """Odbierz kolejke `key` i zwroc ostatni element (None, gdy pusta)."""
    items = coordinator.consume_pending_events(key)
    return items[-1] if items else None
