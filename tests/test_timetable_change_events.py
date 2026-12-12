"""Zdarzenie `new_timetable_change`: zastepstwo, odwolanie, przesuniecie, dzien wolny."""

from __future__ import annotations

from unittest.mock import AsyncMock

from custom_components.librus_apix.coordinator import (
    EVENT_KEYS,
    EVENT_KEY_NEW_TIMETABLE_CHANGE,
    SEED_DOMAINS,
    LibrusDataUpdateCoordinator,
)
from custom_components.librus_apix.lesson_tags import lesson_tag

from .event_helpers import last_event
from .test_coordinator import fake_client  # noqa: F401  (fixture)

DAY = "2026-10-13"  # wtorek


def _lesson(nr=1, *, info=None, struck=False, date=DAY, subject="matematyka"):
    return {
        "subject": subject, "teacher_and_classroom": "Jan Kowalski s31",
        "date": date, "time_from": f"{7 + nr}:00", "time_to": f"{7 + nr}:45",
        "weekday": "wtorek", "lesson_number": nr, "info": info or {},
        "struck": struck,
    }


SUBSTITUTION = {"zastępstwo": {"teacher_swap": "A -> B", "subject_swap": "", "classroom_swap": "", "date_added": ""}}


async def _setup(hass, fake_client, set_now, timetable, schedule=None):
    set_now("2026-10-13 06:00:00")
    fake_client.async_get_timetable_events = AsyncMock(return_value=timetable)
    fake_client.async_get_schedule_events = AsyncMock(return_value=schedule or [])
    fake_client.take_partial = lambda: set()
    fake_client.take_fallback = lambda: set()
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    return coordinator


async def _refresh(hass, coordinator, fake_client, timetable, schedule=None):
    fake_client.async_get_timetable_events = AsyncMock(return_value=timetable)
    if schedule is not None:
        fake_client.async_get_schedule_events = AsyncMock(return_value=schedule)
    await coordinator.async_refresh()
    await hass.async_block_till_done()


def test_lesson_tags_module_is_the_single_source():
    assert lesson_tag({"zastępstwo": {}}) == ("ZASTEPSTWO", "🔄")
    assert lesson_tag({}, struck=True)[0] == "ODWOLANE"
    assert EVENT_KEY_NEW_TIMETABLE_CHANGE in EVENT_KEYS
    assert "timetable" in SEED_DOMAINS


async def test_first_cycle_only_seeds(hass, fake_client, set_now):
    coordinator = await _setup(
        hass, fake_client, set_now, [_lesson(info=SUBSTITUTION)]
    )
    assert "timetable" in coordinator._seeded
    assert coordinator.consume_pending_events("new_timetable_change") == []


async def test_new_substitution_emits_payload(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now, [_lesson(1), _lesson(2)])
    await _refresh(hass, coordinator, fake_client,
                   [_lesson(1), _lesson(2, info=SUBSTITUTION)])
    items = coordinator.consume_pending_events("new_timetable_change")
    assert len(items) == 1
    assert items[0] == {
        "date": DAY, "lesson_number": 2, "subject": "matematyka",
        "time_from": "9:00", "kind": "substitution", "info": SUBSTITUTION,
    }
    # Ten sam stan w nastepnym cyklu: cisza.
    await _refresh(hass, coordinator, fake_client,
                   [_lesson(1), _lesson(2, info=SUBSTITUTION)])
    assert coordinator.consume_pending_events("new_timetable_change") == []


async def test_cancelled_by_struck_and_kind_change_is_new_event(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now,
                               [_lesson(1, info=SUBSTITUTION)])
    await _refresh(hass, coordinator, fake_client, [_lesson(1, struck=True)])
    item = last_event(coordinator, "new_timetable_change")
    assert item["kind"] == "cancelled"


async def test_shift_is_one_event(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now, [_lesson(1)])
    await _refresh(hass, coordinator, fake_client,
                   [_lesson(1, info={"przesunięcie": {"date_added": "x"}})])
    items = coordinator.consume_pending_events("new_timetable_change")
    assert [i["kind"] for i in items] == ["lesson_shift"]


async def test_day_off_is_one_event_per_day_not_per_lesson(hass, fake_client, set_now):
    lessons = [_lesson(n) for n in range(1, 6)]
    coordinator = await _setup(hass, fake_client, set_now, lessons)
    off = [{"date": DAY, "is_day_off": True, "event_type": "day_off", "title": "Dzien wolny"}]
    await _refresh(hass, coordinator, fake_client, lessons, schedule=off)
    items = coordinator.consume_pending_events("new_timetable_change")
    assert len(items) == 1
    assert items[0]["kind"] == "day_off"
    assert items[0]["date"] == DAY
    assert items[0]["lesson_number"] is None


async def test_past_changes_do_not_emit(hass, fake_client, set_now):
    coordinator = await _setup(hass, fake_client, set_now, [_lesson(1, date="2026-10-12")])
    await _refresh(hass, coordinator, fake_client,
                   [_lesson(1, date="2026-10-12", info=SUBSTITUTION)])
    assert coordinator.consume_pending_events("new_timetable_change") == []


async def test_partial_or_fallback_fetch_neither_seeds_nor_emits(hass, fake_client, set_now):
    set_now("2026-10-13 06:00:00")
    fake_client.async_get_timetable_events = AsyncMock(return_value=[_lesson(1)])
    fake_client.take_partial = lambda: {"timetable"}
    fake_client.take_fallback = lambda: set()
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert "timetable" not in coordinator._seeded  # niepelny plan nie seeduje

    fake_client.take_partial = lambda: set()
    fake_client.async_get_timetable_events = AsyncMock(
        return_value=[_lesson(1, info=SUBSTITUTION)]
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert "timetable" in coordinator._seeded           # pelny: seeduje
    assert coordinator.consume_pending_events("new_timetable_change") == []
