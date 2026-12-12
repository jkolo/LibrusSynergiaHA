"""Zdarzenia `new_absence`: klucz po href, zmiana symbolu (usprawiedliwienie), zw."""

from __future__ import annotations

from unittest.mock import AsyncMock

from homeassistant.util import dt as dt_util

from custom_components.librus_apix._data_store import LibrusDataStore
from custom_components.librus_apix.coordinator import (
    LibrusDataUpdateCoordinator,
    _absence_key,
)

from .event_helpers import last_event
from .test_coordinator import fake_client  # noqa: F401  (fixture)


def _att(symbol="nb", href="przegladaj_nb/1", date="2026-10-05", period=2, subject="Matematyka"):
    return {
        "symbol": symbol, "type": "Nieobecność", "date": date, "subject": subject,
        "teacher": "Anna", "period": period, "topic": "", "semester": 1,
        "href": href, "excursion": False,
        "is_present": symbol == "ob", "is_absence": symbol in ("nb", "u"),
        "is_unjustified": symbol == "nb", "is_excused": symbol == "u",
        "is_late": symbol == "sp", "is_release": symbol == "zw",
    }


async def _seeded(hass, fake_client, entries):
    fake_client.async_get_attendance = AsyncMock(return_value=entries)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    return coordinator


async def _refresh(hass, coordinator, fake_client, entries):
    fake_client.async_get_attendance = AsyncMock(return_value=entries)
    await coordinator.async_refresh()
    await hass.async_block_till_done()


def test_key_is_href_else_date_lesson_subject():
    assert _absence_key(_att()) == "przegladaj_nb/1"
    no_href = _att(href="")
    assert _absence_key(no_href) == _absence_key(_att(href="", symbol="u"))
    assert _absence_key(no_href) != _absence_key(_att(href="", period=3))


async def test_new_absence_has_change_new(hass, fake_client):
    coordinator = await _seeded(hass, fake_client, [])
    await _refresh(hass, coordinator, fake_client, [_att()])
    items = coordinator.consume_pending_events("new_absence")
    assert len(items) == 1
    assert items[0]["change"] == "new"
    assert items[0]["previous"] is None
    assert items[0]["symbol"] == "nb"


async def test_justification_emits_same_event_with_change_justified(hass, fake_client):
    coordinator = await _seeded(hass, fake_client, [_att("nb")])
    assert coordinator.consume_pending_events("new_absence") == []
    await _refresh(hass, coordinator, fake_client, [_att("u")])
    item = last_event(coordinator, "new_absence")
    assert item["change"] == "justified"
    assert item["previous"] == "nb"
    assert item["symbol"] == "u"
    # Kolejny cykl bez zmian: cisza.
    await _refresh(hass, coordinator, fake_client, [_att("u")])
    assert coordinator.consume_pending_events("new_absence") == []


async def test_other_symbol_change_is_changed(hass, fake_client):
    coordinator = await _seeded(hass, fake_client, [_att("nb")])
    await _refresh(hass, coordinator, fake_client, [_att("sp")])
    item = last_event(coordinator, "new_absence")
    assert (item["change"], item["previous"], item["symbol"]) == ("changed", "nb", "sp")


async def test_release_zw_emits(hass, fake_client):
    coordinator = await _seeded(hass, fake_client, [])
    await _refresh(hass, coordinator, fake_client, [_att("zw", href="przegladaj_nb/9")])
    item = last_event(coordinator, "new_absence")
    assert item["change"] == "new"
    assert item["symbol"] == "zw"


async def test_two_new_absences_in_one_cycle_give_two_events(hass, fake_client):
    coordinator = await _seeded(hass, fake_client, [])
    await _refresh(hass, coordinator, fake_client, [
        _att(href="a/1", period=1), _att(href="a/2", period=2),
    ])
    assert len(coordinator.consume_pending_events("new_absence")) == 2


async def test_absence_without_href_is_tracked_by_slot(hass, fake_client):
    coordinator = await _seeded(hass, fake_client, [_att("nb", href="")])
    await _refresh(hass, coordinator, fake_client, [_att("u", href="")])
    assert last_event(coordinator, "new_absence")["change"] == "justified"


async def test_symbols_survive_restart_so_justification_is_not_lost(hass, fake_client):
    store = LibrusDataStore(hass, "e_abs", "4.1.0")
    first = LibrusDataUpdateCoordinator(hass, fake_client)
    first.data_store = store
    fake_client.async_get_attendance = AsyncMock(return_value=[_att("nb")])
    await first.async_refresh()
    await hass.async_block_till_done()

    cached = await store.async_load()
    assert cached.absence_symbols == {"przegladaj_nb/1": "nb"}
    second = LibrusDataUpdateCoordinator(hass, fake_client)
    second.restore_from_cache(cached)
    await _refresh(hass, second, fake_client, [_att("u")])
    assert last_event(second, "new_absence")["change"] == "justified"
