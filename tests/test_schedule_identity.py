"""Tozsamosc wpisow terminarza i zadan: klucze `_seen_*`, `SEEN_SCHEMA`, payload."""

from __future__ import annotations

from .event_helpers import last_event

from unittest.mock import AsyncMock, MagicMock

from custom_components.librus_apix.const import SEEN_SCHEMA
from custom_components.librus_apix.coordinator import (
    LibrusDataUpdateCoordinator,
    _homework_key,
    _schedule_key,
)

from .test_coordinator import fake_client  # noqa: F401  (fixture)


def _ev(**over):
    base = {
        "title": "Sprawdzian", "subject": "matematyka", "category": "", "date": "2099-01-05",
        "hour": "", "weekday": "poniedziałek", "description": "Funkcje", "teacher": "Anna",
        "event_type": "exam", "is_exam": True, "is_day_off": False, "days_until": 10,
        "href": "szczegoly/7",
    }
    base.update(over)
    return base


def test_seen_schema_covers_current_key_shapes():
    # v3: terminarz i zadania; v4: oceny z kategoria, nieobecnosci, zmiany planu; v5: zadania po id.
    # STORAGE_VERSION bez zmian.
    assert SEEN_SCHEMA == 5


def test_schedule_key_is_href_and_date_when_href_present():
    assert _schedule_key(_ev()) == _schedule_key(_ev(title="Inny tytul", subject="x"))
    assert _schedule_key(_ev()) != _schedule_key(_ev(date="2099-02-01"))  # przeniesiony
    assert _schedule_key(_ev()) != _schedule_key(_ev(href="szczegoly/8"))


def test_schedule_key_without_href_falls_back_to_content():
    a = _ev(href="")
    assert _schedule_key(a) == _schedule_key(_ev(href="", description="inny opis"))
    assert _schedule_key(a) != _schedule_key(_ev(href="", title="Kartkówka"))
    assert _schedule_key(a) != _schedule_key(_ev(href="szczegoly/7"))


def test_homework_key_uses_subject_and_topic():
    hw = {"subject": "Matematyka", "topic": "Funkcje", "due_date_raw": "2026-10-02 piątek",
          "category": "Zadanie domowe"}
    assert _homework_key(hw) != _homework_key({**hw, "topic": "Ulamki"})
    assert _homework_key(hw) != _homework_key({**hw, "subject": "Fizyka"})
    assert _homework_key(hw) == _homework_key({**hw, "teacher": "inny"})


async def test_retitled_entry_is_not_a_new_schedule_event(hass, fake_client):
    fake_client.async_get_schedule_events = AsyncMock(return_value=[_ev()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()

    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_ev(title="Sprawdzian z funkcji")]
    )
    await coordinator.async_refresh()
    assert last_event(coordinator, "new_schedule_event") is None

    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_ev(title="Sprawdzian z funkcji"), _ev(href="szczegoly/9", title="Nowy")]
    )
    await coordinator.async_refresh()
    assert last_event(coordinator, "new_schedule_event")["title"] == "Nowy"


async def test_event_payload_description_is_capped_at_500(hass, fake_client):
    fake_client.async_get_schedule_events = AsyncMock(return_value=[_ev()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()

    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_ev(), _ev(href="szczegoly/9", description="x" * 2000)]
    )
    await coordinator.async_refresh()
    payload = last_event(coordinator, "new_schedule_event")
    assert len(payload["description"]) == 500
    assert payload["description"].endswith("…")


async def test_fallback_cycle_emits_no_schedule_events(hass, fake_client):
    """Cykl z parserem z biblioteki (`take_partial` = schedule) nie wysyla zdarzen."""
    fake_client.async_get_schedule_events = AsyncMock(return_value=[_ev()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()

    fake_client.take_partial = MagicMock(return_value={"schedule"})
    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_ev(), _ev(href="szczegoly/9", title="Nowy")]
    )
    await coordinator.async_refresh()
    assert last_event(coordinator, "new_schedule_event") is None
    assert last_event(coordinator, "new_exam") is None
    assert [e["title"] for e in coordinator.data["schedule"]] == ["Sprawdzian", "Nowy"]


async def test_moved_exam_alerts_again_but_retitled_one_does_not(hass, fake_client):
    fake_client.async_get_schedule_events = AsyncMock(return_value=[_ev()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()

    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_ev(title="Sprawdzian z funkcji")]
    )
    await coordinator.async_refresh()
    assert last_event(coordinator, "new_exam") is None
    assert last_event(coordinator, "new_schedule_event") is None

    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_ev(title="Sprawdzian z funkcji", date="2099-01-12")]
    )
    await coordinator.async_refresh()
    assert last_event(coordinator, "new_exam")["date"] == "2099-01-12"
    assert last_event(coordinator, "new_schedule_event")["date"] == "2099-01-12"


async def test_exam_without_href_keeps_the_content_key(hass, fake_client):
    fake_client.async_get_schedule_events = AsyncMock(return_value=[_ev(href="")])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_ev(href=""), _ev(href="", title="Inny")]
    )
    await coordinator.async_refresh()
    assert last_event(coordinator, "new_exam")["title"] == "Inny"
