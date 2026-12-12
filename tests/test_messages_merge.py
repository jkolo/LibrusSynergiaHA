"""Scalanie wiadomosci z delta-fetchu: swiezy `unread`, duza skrzynka."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from custom_components.librus_apix._data_store import LibrusDataStore
from custom_components.librus_apix.coordinator import LibrusDataUpdateCoordinator

from .event_helpers import last_event
from .test_coordinator import fake_client  # noqa: F401  (fixture)


def _msg(n: int, *, unread: bool = True, date: str | None = None) -> dict:
    return {
        "author": "Wychowawca", "title": f"Zebranie {n}",
        "date": date or f"2026-10-01 {n // 60 % 24:02d}:{n % 60:02d}:00",
        "href": f"m{n}", "unread": unread, "has_attachment": False,
    }


async def _seeded(hass, fake_client, msgs):
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    fake_client.async_get_messages = AsyncMock(return_value=msgs)
    await coordinator.async_refresh()  # seeding
    await hass.async_block_till_done()
    coordinator.consume_pending_events("new_message")
    return coordinator


async def test_read_in_librus_drops_unread_next_cycle(hass, fake_client):
    coordinator = await _seeded(hass, fake_client, [_msg(1), _msg(2)])
    assert all(m["unread"] for m in coordinator.data["messages"])

    fake_client.async_get_messages = AsyncMock(
        return_value=[_msg(1, unread=False), _msg(2)]
    )
    await coordinator.async_refresh()

    by_href = {m["href"]: m for m in coordinator.data["messages"]}
    assert by_href["m1"]["unread"] is False
    assert by_href["m2"]["unread"] is True
    assert len(coordinator.data["messages"]) == 2
    assert last_event(coordinator, "new_message") is None


async def test_merge_keeps_local_fields_and_dismissed(hass, fake_client):
    coordinator = await _seeded(hass, fake_client, [_msg(1)])
    coordinator.data["messages"][0]["local_note"] = "keep"
    coordinator.read_messages_store = MagicMock(is_read=lambda h: h == "m1")

    fake_client.async_get_messages = AsyncMock(return_value=[_msg(1, unread=False)])
    await coordinator.async_refresh()

    msg = coordinator.data["messages"][0]
    assert msg["unread"] is False
    assert msg["local_note"] == "keep"
    assert msg["notification_dismissed"] is True


async def test_large_inbox_restart_announces_only_genuinely_new(hass, fake_client):
    """Regresja scenariusza po restarcie; sam nie rozroznia LRU od historii.

    Zbior widzianych jest dzis nieograniczony, wiec ten test przechodzi tez bez
    sprawdzania historii; sprawdzanie historii pilnuje test
    `test_history_in_data_blocks_announcement_without_seen_set`.
    """
    inbox = [_msg(i) for i in range(600)]
    fake_client.async_get_messages = AsyncMock(return_value=inbox)
    store = LibrusDataStore(hass, "e1", "4.1.0")
    first = LibrusDataUpdateCoordinator(hass, fake_client)
    first.data_store = store
    await first.async_refresh()
    await hass.async_block_till_done()
    first.consume_pending_events("new_message")

    second = LibrusDataUpdateCoordinator(hass, fake_client)
    second.restore_from_cache(await store.async_load())
    assert len(second.data["messages"]) == 600
    # Delta-fetch po restarcie: pierwsza strona z kilkoma starymi wiadomosciami.
    # Realistyczna strona graniczna: najnowsze wiadomosci (data rosnie z numerem).
    fake_client.async_get_messages = AsyncMock(
        return_value=[_msg(600), _msg(599), _msg(598)]
    )
    await second.async_refresh()

    events = second.consume_pending_events("new_message")
    assert [e["href"] for e in events] == ["m600"]
    assert len(second.data["messages"]) == 601


async def test_history_in_data_blocks_announcement_without_seen_set(hass, fake_client):
    """Wiadomosc z pelnej historii nie jest "nowa" nawet po utracie zbioru widzianych."""
    coordinator = await _seeded(hass, fake_client, [_msg(i) for i in range(600)])
    coordinator._seen_message_hrefs.clear()

    fake_client.async_get_messages = AsyncMock(return_value=[_msg(600), _msg(599)])
    await coordinator.async_refresh()

    events = coordinator.consume_pending_events("new_message")
    assert [e["href"] for e in events] == ["m600"]


def _unread_count(coordinator) -> int:
    return sum(1 for m in coordinator.data["messages"] if m["unread"])


async def test_unread_message_read_on_later_page_drops_unread_count(hass, fake_client):
    msgs = [_msg(i, date=f"2026-10-{30 - i:02d} 10:00:00") for i in range(5)]
    coordinator = await _seeded(hass, fake_client, msgs)
    assert _unread_count(coordinator) == 5

    # Librus: m4 (najstarsza, strona 2) przeczytana; strony sa ciagle, wiec
    # klient zwraca wszystko do niej wlacznie.
    fresh = [dict(m) for m in msgs[:4]] + [
        _msg(4, unread=False, date="2026-10-26 10:00:00")]
    fake_client.async_get_messages = AsyncMock(return_value=fresh)
    await coordinator.async_refresh()

    assert _unread_count(coordinator) == 4
    assert [m["href"] for m in coordinator.data["messages"]] == [f"m{i}" for i in range(5)]
    # fetcher dostal liste nieprzeczytanych do doczytania
    kwargs = fake_client.async_get_messages.call_args.kwargs
    assert kwargs["unread_hrefs"] == frozenset(f"m{i}" for i in range(5))


async def test_deleted_unread_message_inside_fetched_range_is_dropped(hass, fake_client):
    msgs = [_msg(0, date="2026-10-30 10:00:00"),
            _msg(1, date="2026-10-29 10:00:00"),
            _msg(2, date="2026-10-28 10:00:00"),
            _msg(3, date="2026-10-01 10:00:00")]
    coordinator = await _seeded(hass, fake_client, msgs)
    assert _unread_count(coordinator) == 4

    # m1 usunieta w Librusie: strona konczy sie na m2, m3 jest poza zakresem.
    fake_client.async_get_messages = AsyncMock(return_value=[msgs[0], msgs[2]])
    await coordinator.async_refresh()

    hrefs = [m["href"] for m in coordinator.data["messages"]]
    assert "m1" not in hrefs
    assert "m3" in hrefs  # starsza niz najstarsza pobrana: zostaje
    assert _unread_count(coordinator) == 3


async def test_same_date_as_oldest_fetched_is_kept(hass, fake_client):
    msgs = [_msg(0, date="2026-10-30 10:00:00"), _msg(1, date="2026-10-29 10:00:00"),
            _msg(2, date="2026-10-29 10:00:00")]
    coordinator = await _seeded(hass, fake_client, msgs)
    fake_client.async_get_messages = AsyncMock(return_value=[msgs[0], msgs[1]])
    await coordinator.async_refresh()
    assert {m["href"] for m in coordinator.data["messages"]} == {"m0", "m1", "m2"}


async def test_fresh_duplicates_are_deduplicated(hass, fake_client):
    coordinator = await _seeded(hass, fake_client, [_msg(0)])
    fake_client.async_get_messages = AsyncMock(
        return_value=[_msg(0, unread=False), _msg(0, unread=True), _msg(1)]
    )
    await coordinator.async_refresh()
    msgs = [m["href"] for m in coordinator.data["messages"]]
    assert sorted(msgs) == ["m0", "m1"]
    assert next(m for m in coordinator.data["messages"] if m["href"] == "m0")["unread"] is False
