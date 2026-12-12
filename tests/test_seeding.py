"""Seeding per dziedzina, schemat kluczy i odswiezenie po aktualizacji."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from custom_components.librus_apix._data_store import LibrusDataStore
from custom_components.librus_apix.const import (
    DOMAIN,
    EVENT_NOWA_WIADOMOSC,
    SEEN_SCHEMA,
)
from custom_components.librus_apix.coordinator import (
    SEED_DOMAINS,
    LibrusDataUpdateCoordinator,
)

from .test_coordinator import fake_client  # noqa: F401  (fixture)


def _msg(n: int) -> dict:
    return {
        "author": "Wychowawca", "title": f"Zebranie {n}", "date": "2026-10-01",
        "href": f"m{n}", "unread": True, "has_attachment": False,
    }


def _grade(subject: str) -> dict:
    return {
        "subject": subject, "grade": "5", "date": "2025-09-15",
        "category": "Sprawdzian", "teacher": "Anna", "semester": 1, "type": "numeric",
    }


async def _restart(hass, fake_client, store) -> LibrusDataUpdateCoordinator:
    """Nowy koordynator wystartowany z cache, jak async_setup_entry."""
    cached = await store.async_load()
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    coordinator.data = cached.data
    coordinator._seed_seen_sets_from_data(coordinator.data)
    coordinator._seeded = set(cached.seeded)
    coordinator._first_run = False
    return coordinator


async def test_failed_first_fetch_then_restart_then_fetch_emits_nothing(
    hass, fake_client
):
    """Wiadomosci None w 1. cyklu, restart z cache, potem 5 wiadomosci: 0 zdarzen."""
    fake_client.async_get_messages = AsyncMock(return_value=None)
    store = LibrusDataStore(hass, "e1", "4.1.0")
    first = LibrusDataUpdateCoordinator(hass, fake_client)
    first.data_store = store
    await first.async_refresh()
    await hass.async_block_till_done()
    assert "messages" not in first._seeded
    assert "grades" in first._seeded

    second = await _restart(hass, fake_client, store)
    assert "messages" not in second._seeded
    bus: list = []
    hass.bus.async_listen(EVENT_NOWA_WIADOMOSC, lambda e: bus.append(e.data))
    fake_client.async_get_messages = AsyncMock(return_value=[_msg(i) for i in range(5)])
    await second.async_refresh()
    await hass.async_block_till_done()

    assert second.consume_pending_event("new_message") is None
    assert bus == []
    assert "messages" in second._seeded

    # Teraz dziedzina jest zapamietana — kolejna wiadomosc emituje.
    fake_client.async_get_messages = AsyncMock(return_value=[_msg(9)])
    await second.async_refresh()
    await hass.async_block_till_done()
    assert second.consume_pending_event("new_message")["href"] == "m9"
    assert [e["href"] for e in bus] == ["m9"]


async def test_domain_missing_from_seeded_only_seeds(hass, fake_client):
    """Nowa dziedzina w cache bez wpisu w `_seeded`: tylko seed, bez zdarzen."""
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    coordinator.data = {"grades": [_grade("Matematyka")], "messages": []}
    coordinator._seed_seen_sets_from_data(coordinator.data)
    coordinator._seeded = set(SEED_DOMAINS) - {"grades"}
    coordinator._first_run = False
    fake_client.async_get_grades = AsyncMock(
        return_value=[_grade("Matematyka"), _grade("Historia")]
    )

    await coordinator.async_refresh()

    assert coordinator.consume_pending_event("new_grade") is None
    assert "grades" in coordinator._seeded

    fake_client.async_get_grades = AsyncMock(
        return_value=[_grade("Matematyka"), _grade("Historia"), _grade("Polski")]
    )
    await coordinator.async_refresh()
    assert coordinator.consume_pending_event("new_grade")["subject"] == "Polski"


async def test_failed_domain_is_not_marked_seeded(hass, fake_client):
    fake_client.async_get_homework = AsyncMock(return_value=None)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)

    await coordinator.async_refresh()

    assert "homework" not in coordinator._seeded
    assert {"grades", "messages", "schedule", "upcoming_exams", "notes"} <= coordinator._seeded


async def test_failed_fetch_does_not_emit_cached_items(hass, fake_client):
    """Dziedzina z nieudanym pobraniem (dane z cache) nie przechodzi przez emitery."""
    fake_client.async_get_announcements = AsyncMock(
        return_value=[{"date": "d", "title": "A", "author": "", "description": ""}]
    )
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    coordinator._seen_announcement_keys.clear()  # symulacja utraconego seen-setu

    fake_client.async_get_announcements = AsyncMock(return_value=None)
    await coordinator.async_refresh()

    assert coordinator.consume_pending_event("new_announcement") is None


async def test_seeded_is_saved_with_data(hass, fake_client):
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    coordinator.data_store = AsyncMock()
    coordinator.data_store.async_save = AsyncMock()

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    kwargs = coordinator.data_store.async_save.call_args.kwargs
    assert "grades" in kwargs["seeded"]


async def test_first_run_flag_only_skips_jitter(hass, fake_client):
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    assert coordinator._first_run is True

    await coordinator.async_refresh()

    assert coordinator._first_run is False


# ---------------------------------------------------------------------------
# Setup: schemat kluczy i wersja integracji
# ---------------------------------------------------------------------------


async def _write_cache(hass, entry, *, schema, version, seeded):
    store = Store(hass, 1, f"librus_apix.{entry.entry_id}.data_cache")
    await store.async_save({
        "_saved_at": dt_util.utcnow().isoformat(),
        "_seen_schema": schema,
        "_integration_version": version,
        "_seeded": seeded,
        "data": {
            "student_info": None, "grades": [_grade("Matematyka")], "messages": [],
            "grades_by_subject": {}, "upcoming_exams": [], "schedule": [],
            "timetable": [], "attendance": [], "announcements": [],
            "current_semester": 1,
        },
    })


async def test_other_seen_schema_loads_cache_and_seeds_without_events(
    hass, mock_config_entry, mock_librus_client
):
    mock_config_entry.add_to_hass(hass)
    await _write_cache(
        hass, mock_config_entry, schema=SEEN_SCHEMA + 1, version="x",
        seeded=list(SEED_DOMAINS),
    )

    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = mock_config_entry.runtime_data.coordinator
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert coordinator.data["grades"][0]["subject"] == "Matematyka"  # cache zostal
    assert coordinator._seeded == set()

    mock_librus_client.async_get_grades = AsyncMock(
        return_value=[_grade("Matematyka"), _grade("Historia")]
    )
    with patch.object(coordinator, "_emit_grades") as emit:
        await coordinator.async_refresh()

    # Encje zdarzen zjadaja bufor, wiec sprawdzamy sam emiter.
    emit.assert_not_called()
    assert "grades" in coordinator._seeded


async def test_same_schema_keeps_seeded_and_emits(
    hass, mock_config_entry, mock_librus_client
):
    from custom_components.librus_apix import async_get_integration

    version = str((await async_get_integration(hass, DOMAIN)).version)
    mock_config_entry.add_to_hass(hass)
    await _write_cache(
        hass, mock_config_entry, schema=SEEN_SCHEMA, version=version,
        seeded=list(SEED_DOMAINS),
    )

    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = mock_config_entry.runtime_data.coordinator
    assert coordinator._seeded == set(SEED_DOMAINS)

    mock_librus_client.async_get_grades = AsyncMock(
        return_value=[_grade("Matematyka"), _grade("Historia")]
    )
    with patch.object(coordinator, "_emit_grades") as emit:
        await coordinator.async_refresh()

    emit.assert_called_once()
    assert emit.call_args.args[0][-1]["subject"] == "Historia"


async def test_other_integration_version_schedules_refresh_in_60s(
    hass, mock_config_entry, mock_librus_client
):
    mock_config_entry.add_to_hass(hass)
    await _write_cache(
        hass, mock_config_entry, schema=SEEN_SCHEMA, version="0.0.0-old",
        seeded=list(SEED_DOMAINS),
    )

    with patch("custom_components.librus_apix.async_call_later") as call_later:
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = mock_config_entry.runtime_data.coordinator
    call_later.assert_called_once_with(hass, 60, coordinator._scheduled_refresh)
    assert coordinator._unsub_next is call_later.return_value


async def test_same_version_fresh_cache_uses_normal_schedule(
    hass, mock_config_entry, mock_librus_client
):
    from custom_components.librus_apix import async_get_integration

    version = str((await async_get_integration(hass, DOMAIN)).version)
    mock_config_entry.add_to_hass(hass)
    await _write_cache(
        hass, mock_config_entry, schema=SEEN_SCHEMA, version=version,
        seeded=list(SEED_DOMAINS),
    )

    with patch("custom_components.librus_apix.async_call_later") as call_later:
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert all(c.args[1] != 60 for c in call_later.call_args_list)
