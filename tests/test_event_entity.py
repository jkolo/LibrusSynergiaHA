"""Tests for the new event entity platform (PR 4)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.librus_apix.const import DOMAIN
from custom_components.librus_apix.coordinator import LibrusDataUpdateCoordinator


# ---------------------------------------------------------------------------
# Coordinator pending-events queue
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_entry(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"username": "test_user", "password": "p"},
        unique_id="test_user",
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def fake_client_with_messages(mock_student_info):
    client = MagicMock()
    client.username = "test_user"
    client.async_authenticate = AsyncMock(return_value=True)
    client.async_get_student_information = AsyncMock(return_value=mock_student_info)
    client.async_get_grades = AsyncMock(return_value=[])
    client.async_get_messages = AsyncMock(return_value=[])
    client.async_get_schedule_events = AsyncMock(return_value=[])
    client.async_get_timetable_events = AsyncMock(return_value=[])
    client.async_get_attendance = AsyncMock(return_value=[])
    client.async_get_homework = AsyncMock(return_value=[])
    client.async_get_notes = AsyncMock(return_value=[])
    client.async_get_homework_assignments = AsyncMock(return_value=None)
    client.async_get_behavior = AsyncMock(return_value={})
    client.async_get_librus_averages = AsyncMock(return_value={})
    client.async_get_completed_lessons = AsyncMock(return_value=[])
    client.async_get_attendance_stats = AsyncMock(return_value=None)
    client.async_get_announcements = AsyncMock(return_value=[])
    return client


async def test_consume_pending_event_returns_none_when_empty(
    hass: HomeAssistant, fake_client_with_messages
):
    """Bez pending eventow, consume zwraca None."""
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client_with_messages)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.consume_pending_events("new_message") == []


async def test_new_message_creates_pending_event_and_consume_clears_it(
    hass: HomeAssistant, fake_client_with_messages
):
    """Druga sync z nowa wiadomoscia → consume_pending_events('new_message')
    zwraca payload, kolejne wywolanie zwraca None."""
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client_with_messages)
    # 1st refresh: seed only.
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    # 2nd refresh: new message.
    fake_client_with_messages.async_get_messages = AsyncMock(return_value=[
        {"author": "Anna", "title": "Wycieczka", "date": "2026-04-15",
         "href": "/m/1", "unread": True, "has_attachment": False},
    ])
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    payloads = coordinator.consume_pending_events("new_message")
    assert len(payloads) == 1
    payload = payloads[0]
    assert payload["sender"] == "Anna"
    assert payload["title"] == "Wycieczka"
    assert payload["date"] == "2026-04-15"
    assert payload["has_attachment"] is False

    # Konsumpcja czysci kolejke.
    assert coordinator.consume_pending_events("new_message") == []


async def test_new_grade_creates_pending_event(
    hass: HomeAssistant, fake_client_with_messages
):
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client_with_messages)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    fake_client_with_messages.async_get_grades = AsyncMock(return_value=[
        {"subject": "Mat", "grade": "5", "value": 5.0, "counts": True,
         "weight": 3, "date": "2026-04-15", "category": "Sprawdzian",
         "description": "", "title": "", "teacher": "Anna",
         "semester": 2, "type": "numeric"},
    ])
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    payloads = coordinator.consume_pending_events("new_grade")
    assert len(payloads) == 1
    payload = payloads[0]
    assert payload["subject"] == "Mat"
    assert payload["grade"] == "5"
    assert payload["category"] == "Sprawdzian"


# ---------------------------------------------------------------------------
# Event entity
# ---------------------------------------------------------------------------


async def test_event_entities_exist_after_setup(
    hass: HomeAssistant, mock_librus_client, mock_config_entry
):
    """Po setup integracji w entity_registry istnieje 7 event entities,
    po jednym dla kazdego klucza (new_grade/_message/_exam/_announcement/
    _absence/_homework/_schedule_event)."""
    from homeassistant.helpers import entity_registry as er

    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    expected_keys = (
        "new_grade", "new_message", "new_exam",
        "new_announcement", "new_absence",
        "new_homework", "new_schedule_event", "new_note", "new_behavior_entry",
        "new_timetable_change",
    )
    registry = er.async_get(hass)
    event_entries = [
        entry for entry in registry.entities.values()
        if entry.domain == "event" and entry.config_entry_id == mock_config_entry.entry_id
    ]
    unique_ids = {entry.unique_id for entry in event_entries}
    for key in expected_keys:
        expected_uid = f"{mock_config_entry.entry_id}_{key}"
        assert expected_uid in unique_ids, (
            f"event entity z unique_id={expected_uid} powinno istniec po setup"
        )
    assert len(event_entries) == 10


# ---------------------------------------------------------------------------
# Bus events removed (BREAKING)
# ---------------------------------------------------------------------------


async def test_no_bus_events_fired_on_new_message(
    hass: HomeAssistant, fake_client_with_messages
):
    """v3 BREAKING: stary `librus_apix_new_message` bus event NIE leci.

    Migracja: automation triggeruje sie po state event entity, nie po bus.
    """
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client_with_messages)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    fired: list = []
    hass.bus.async_listen("librus_apix_new_message", lambda e: fired.append(e))

    fake_client_with_messages.async_get_messages = AsyncMock(return_value=[
        {"author": "Anna", "title": "Wycieczka", "date": "2026-04-15",
         "href": "/m/1", "unread": True, "has_attachment": False},
    ])
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert fired == []


# ---------------------------------------------------------------------------
# Kilka zdarzen w jednym cyklu
# ---------------------------------------------------------------------------


def _grade(subject: str, value: str, day: str = "2026-04-15") -> dict:
    return {"subject": subject, "grade": value, "value": float(value), "counts": True,
            "weight": 1, "date": day, "category": "Kartkowka", "description": "",
            "title": "", "teacher": "Anna", "semester": 2, "type": "numeric"}


async def test_several_new_grades_are_all_queued_in_order(
    hass: HomeAssistant, fake_client_with_messages
):
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client_with_messages)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    fake_client_with_messages.async_get_grades = AsyncMock(return_value=[
        _grade("Mat", "5"), _grade("Pol", "4"), _grade("Fiz", "3"),
    ])
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    items = coordinator.consume_pending_events("new_grade")
    assert [i["subject"] for i in items] == ["Fiz", "Mat", "Pol"]  # data, przedmiot
    assert coordinator.consume_pending_events("new_grade") == []


async def test_queue_is_capped_and_drops_oldest_with_warning(
    hass: HomeAssistant, fake_client_with_messages, caplog
):
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client_with_messages)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    fake_client_with_messages.async_get_grades = AsyncMock(return_value=[
        _grade("Mat", "5", f"2026-04-{d:02d}") for d in range(1, 13)
    ])
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    items = coordinator.consume_pending_events("new_grade")
    assert len(items) == 10
    assert items[0]["date"] == "2026-04-03"  # dwie najstarsze odrzucone
    assert caplog.text.count("oldest") == 2


async def test_event_entity_fires_one_state_change_per_pending_item(
    hass: HomeAssistant, mock_librus_client, mock_config_entry
):
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import async_capture_events

    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = mock_config_entry.runtime_data.coordinator
    entity_id = er.async_get(hass).async_get_entity_id(
        "event", DOMAIN, f"{mock_config_entry.entry_id}_new_grade"
    )
    assert entity_id

    changes = async_capture_events(hass, "state_changed")
    mock_librus_client.async_get_grades = AsyncMock(return_value=[
        _grade("Matematyka", "5"), _grade("Matematyka", "4", "2026-04-16"),
        _grade("Polski", "3", "2026-04-17"),
    ])
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    grade_changes = [
        e for e in changes
        if e.data["entity_id"] == entity_id
        and e.data["new_state"].attributes.get("event_type") == "new"
    ]
    assert [e.data["new_state"].attributes["subject"] for e in grade_changes] == [
        "Matematyka", "Matematyka", "Polski",
    ]
    # Kazde zdarzenie ma inny stan (znacznik czasu), wiec wyzwalacze
    # `to:`/`from:`/`not_from:` widza wszystkie, nie tylko pierwsze.
    states = [e.data["new_state"].state for e in grade_changes]
    assert len(set(states)) == 3


async def test_same_day_same_value_different_category_gives_two_events(
    hass: HomeAssistant, fake_client_with_messages
):
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client_with_messages)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    kartkowka = dict(_grade("Mat", "5"), category="Kartkowka", comment="Brawo")
    sprawdzian = dict(_grade("Mat", "5"), category="Sprawdzian")
    fake_client_with_messages.async_get_grades = AsyncMock(
        return_value=[kartkowka, sprawdzian]
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    items = coordinator.consume_pending_events("new_grade")
    assert [i["category"] for i in items] == ["Kartkowka", "Sprawdzian"]
    assert items[0]["comment"] == "Brawo"
    assert items[1]["comment"] == ""
