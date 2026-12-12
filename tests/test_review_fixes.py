"""Poprawki po review pakietu 4: seen-sety bez limitu, kolejnosc, miesiace, kolejki."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from custom_components.librus_apix._data_store import LibrusDataStore
from custom_components.librus_apix.coordinator import LibrusDataUpdateCoordinator

from .event_helpers import last_event
from .test_coordinator import fake_client  # noqa: F401  (fixture)


def _ev(i: int, month: str = "2026-10") -> dict:
    return {
        "title": f"Wpis {i}", "subject": "", "category": "", "date": f"{month}-{i % 28 + 1:02d}",
        "hour": "", "weekday": "", "description": "", "teacher": "",
        "event_type": "other", "is_exam": False, "is_day_off": False,
        "href": f"terminarz/szczegoly/{i}",
    }


async def _setup(hass, client, set_now, now="2026-10-01 06:00:00"):
    set_now(now)
    client.take_partial = lambda: set()
    client.take_fallback = lambda: set()
    coordinator = LibrusDataUpdateCoordinator(hass, client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    return coordinator


async def _refresh(hass, coordinator):
    await coordinator.async_refresh()
    await hass.async_block_till_done()


# --- 1: brak klifu seen-setu --------------------------------------------------


async def test_700_schedule_entries_second_identical_cycle_emits_nothing(
    hass, fake_client, set_now
):
    coordinator = await _setup(hass, fake_client, set_now)
    entries = [_ev(i) for i in range(700)]
    fake_client.async_get_schedule_events = AsyncMock(return_value=entries)
    await _refresh(hass, coordinator)
    coordinator.consume_pending_events("new_schedule_event")  # pierwsze pojawienie sie
    await _refresh(hass, coordinator)
    assert coordinator.consume_pending_events("new_schedule_event") == []
    assert len(coordinator._seen_schedule_keys) == 700


async def test_700_grades_second_identical_cycle_emits_nothing(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now)
    grades = [
        {"subject": f"P{i}", "grade": "5", "date": "2026-09-01", "category": "k",
         "teacher": "t", "semester": 1, "type": "numeric"} for i in range(700)
    ]
    fake_client.async_get_grades = AsyncMock(return_value=grades)
    await _refresh(hass, coordinator)
    coordinator.consume_pending_events("new_grade")
    await _refresh(hass, coordinator)
    assert coordinator.consume_pending_events("new_grade") == []


# --- 3: kolejnosc emisji ------------------------------------------------------


def _msg(i: int) -> dict:
    return {"author": "A", "title": f"M{i}", "date": "2026-10-01", "href": f"m{i}",
            "unread": True, "has_attachment": False}


async def test_12_messages_deliver_10_newest_and_last_is_newest(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now)
    # Lista od najnowszej: m0 najnowsza.
    fake_client.async_get_messages = AsyncMock(return_value=[_msg(i) for i in range(12)])
    await _refresh(hass, coordinator)
    items = coordinator.consume_pending_events("new_message")
    assert len(items) == 10
    assert items[-1]["href"] == "m0"
    assert items[0]["href"] == "m9"


async def test_announcements_are_queued_oldest_first(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now)
    fake_client.async_get_announcements = AsyncMock(return_value=[
        {"title": "nowe", "author": "", "description": "", "date": "2026-10-02"},
        {"title": "stare", "author": "", "description": "", "date": "2026-10-01"},
    ])
    await _refresh(hass, coordinator)
    assert [i["title"] for i in coordinator.consume_pending_events("new_announcement")] == [
        "stare", "nowe",
    ]


async def test_announcement_event_description_is_shortened(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now)
    fake_client.async_get_announcements = AsyncMock(return_value=[
        {"title": "dlugie", "author": "", "description": "x" * 5000, "date": "2026-10-02"},
    ])
    await _refresh(hass, coordinator)
    (item,) = coordinator.consume_pending_events("new_announcement")
    assert len(item["description"]) == 500


# --- 4: miesiac wchodzacy w horyzont -----------------------------------------


async def test_month_entering_horizon_is_seeded_without_events(hass, fake_client, set_now):
    fake_client.async_get_schedule_events = AsyncMock(return_value=[_ev(1)])
    coordinator = await _setup(hass, fake_client, set_now, "2026-10-01 06:00:00")
    await _refresh(hass, coordinator)
    assert coordinator.consume_pending_events("new_schedule_event") == []
    assert coordinator._schedule_months == {"2026-10", "2026-11"}

    set_now("2026-10-30 06:00:00")  # horyzont obejmuje juz grudzien
    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_ev(1), _ev(50, "2026-12")]
    )
    await _refresh(hass, coordinator)
    assert coordinator.consume_pending_events("new_schedule_event") == []

    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_ev(1), _ev(50, "2026-12"), _ev(60, "2026-12")]
    )
    await _refresh(hass, coordinator)
    assert [i["title"] for i in coordinator.consume_pending_events("new_schedule_event")] == [
        "Wpis 60"
    ]


async def test_schedule_months_persist_in_cache(hass, fake_client, set_now):
    store = LibrusDataStore(hass, "e_months", "4.1.0")
    set_now("2026-10-01 06:00:00")
    fake_client.take_partial = lambda: set()
    fake_client.take_fallback = lambda: set()
    first = LibrusDataUpdateCoordinator(hass, fake_client)
    first.data_store = store
    await first.async_refresh()
    await hass.async_block_till_done()
    cached = await store.async_load()
    assert cached.schedule_months == frozenset({"2026-10", "2026-11"})
    second = LibrusDataUpdateCoordinator(hass, fake_client)
    second.restore_from_cache(cached)
    assert second._schedule_months == {"2026-10", "2026-11"}


# --- 5: kolejka nieodebrana nie wisi ----------------------------------------


async def test_unconsumed_queue_is_cleared_at_next_cycle(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now)
    fake_client.async_get_messages = AsyncMock(return_value=[_msg(1)])
    await _refresh(hass, coordinator)  # nikt nie odbiera (wylaczona encja)
    assert coordinator._pending_events["new_message"]
    fake_client.async_get_messages = AsyncMock(return_value=[])
    await _refresh(hass, coordinator)
    assert coordinator._pending_events == {}


# --- 6: plan wymaga terminarza -----------------------------------------------


async def test_timetable_domain_requires_complete_schedule(hass, fake_client, set_now):
    set_now("2026-10-01 06:00:00")
    fake_client.take_partial = lambda: {"schedule"}
    fake_client.take_fallback = lambda: set()
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert "timetable" not in coordinator._seeded
    assert "schedule" not in coordinator._seeded


# --- 8: powtorzone oceny -----------------------------------------------------


def _g(date="2026-10-01", category="Kartkowka", grade="+"):
    return {"subject": "Mat", "grade": grade, "date": date, "category": category,
            "teacher": "t", "semester": 1, "type": "numeric"}


async def test_two_identical_grades_same_day_are_two_events(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now)
    fake_client.async_get_grades = AsyncMock(return_value=[_g(), _g()])
    await _refresh(hass, coordinator)
    assert len(coordinator.consume_pending_events("new_grade")) == 2
    await _refresh(hass, coordinator)
    assert coordinator.consume_pending_events("new_grade") == []
    fake_client.async_get_grades = AsyncMock(return_value=[_g(), _g(), _g()])
    await _refresh(hass, coordinator)
    assert len(coordinator.consume_pending_events("new_grade")) == 1


# --- 9: is_recent nie jest przechowywane -------------------------------------


async def test_is_recent_is_not_stored_in_data(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now)
    fake_client.async_get_messages = AsyncMock(return_value=[_msg(1)])
    await _refresh(hass, coordinator)
    assert "is_recent" not in coordinator.data["messages"][0]
    for grades in coordinator.data["grades_by_subject"].values():
        assert all("is_recent" not in g for g in grades)


# --- 10: piatkowy wieczor nie jest ucinany -----------------------------------


async def test_friday_evening_refresh_is_not_clamped(hass, fake_client, set_now):
    import random

    set_now("2026-10-09 20:00:00")  # piatek: dzien nauki, interwal bazowy
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client, rng=random.Random(3))
    with patch("custom_components.librus_apix.coordinator.async_call_later") as call_later:
        coordinator.schedule_next_refresh()
    delay = call_later.call_args.args[1]
    assert 90 * 60 <= delay <= 150 * 60
