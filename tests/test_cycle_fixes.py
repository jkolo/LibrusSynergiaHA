"""Poprawki po review: czesciowe pobrania, galaz bez ocen, cykle bez logowania."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.helpers import issue_registry as ir
from librus_apix.timetable import Period

from custom_components.librus_apix import LibrusApiClient
from custom_components.librus_apix.const import DOMAIN
from custom_components.librus_apix.coordinator import (
    ISSUE_LIB_OUTDATED,
    LibrusDataUpdateCoordinator,
)

from .test_coordinator import fake_client  # noqa: F401  (fixture)


def _msg(n: int) -> dict:
    return {
        "author": "A", "title": f"T{n}", "date": "2026-10-01", "href": f"m{n}",
        "unread": True, "has_attachment": False,
    }


# ---------------------------------------------------------------------------
# 5. Czesciowe pobranie nie seeduje dziedziny
# ---------------------------------------------------------------------------


async def test_client_reports_partial_schedule_and_timetable(hass) -> None:
    c = LibrusApiClient("user", "pass")
    c._client, c._token = MagicMock(), "t"
    nxt = (date.today().replace(day=1) + timedelta(days=32)).replace(day=1)

    def _sched(_c, month, year):
        if int(month) == nxt.month:
            raise RuntimeError("503")
        return defaultdict(list), False

    with (
        patch.object(c, "_apply_headers"),
        patch("custom_components.librus_apix.time.sleep"),
        patch("custom_components.librus_apix._fetch_schedule_month", side_effect=_sched),
    ):
        assert await c.async_get_schedule_events(months_ahead=2, only_exams=False) == []
    assert c.take_partial() == {"schedule"}
    assert c.take_partial() == set()  # odbior czysci

    monday = date.today() - timedelta(days=date.today().weekday())

    def _tt(_c, monday_dt):
        if monday_dt.date() != monday:
            raise RuntimeError("503")
        return [[Period("m", "", monday.isoformat(), "8", "9", "x", {}, 1, None, None)]], False

    with (
        patch.object(c, "_apply_headers"),
        patch("custom_components.librus_apix.time.sleep"),
        patch("custom_components.librus_apix._fetch_timetable_week", side_effect=_tt),
    ):
        await c.async_get_timetable_events(weeks_ahead=2)
    assert c.take_partial() == {"timetable"}


async def test_complete_fetch_is_not_partial(hass) -> None:
    c = LibrusApiClient("user", "pass")
    c._client, c._token = MagicMock(), "t"
    with (
        patch.object(c, "_apply_headers"),
        patch("custom_components.librus_apix._fetch_schedule_month", return_value=(defaultdict(list), False)),
    ):
        await c.async_get_schedule_events(months_ahead=1, only_exams=False)
    assert c.take_partial() == set()


async def test_partial_schedule_is_not_seeded_nor_emitted(hass, fake_client) -> None:
    fake_client.take_partial = MagicMock(return_value={"schedule"})
    fake_client.async_get_schedule_events = AsyncMock(return_value=[
        {"date": "2099-01-01", "title": "S", "subject": "m", "is_exam": True}
    ])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)

    await coordinator.async_refresh()

    assert "schedule" not in coordinator._seeded
    assert "upcoming_exams" not in coordinator._seeded
    assert "grades" in coordinator._seeded
    assert coordinator.data["schedule"]  # dane i tak pokazujemy

    # Pelne pobranie: dopiero teraz seed (bez zdarzen).
    fake_client.take_partial = MagicMock(return_value=set())
    await coordinator.async_refresh()
    assert {"schedule", "upcoming_exams"} <= coordinator._seeded
    assert coordinator.consume_pending_event("new_schedule_event") is None
    assert coordinator.consume_pending_event("new_exam") is None


async def test_partial_schedule_does_not_emit_when_already_seeded(
    hass, fake_client
) -> None:
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    fake_client.take_partial = MagicMock(return_value={"schedule"})
    fake_client.async_get_schedule_events = AsyncMock(return_value=[
        {"date": "2099-01-01", "title": "S", "subject": "m", "is_exam": True}
    ])

    await coordinator.async_refresh()

    assert coordinator.consume_pending_event("new_schedule_event") is None


# ---------------------------------------------------------------------------
# 7. Galaz "oceny None" tez emituje, zapisuje cache i konczy first_run
# ---------------------------------------------------------------------------


async def test_grades_none_branch_emits_new_messages_and_saves(hass, fake_client) -> None:
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    coordinator.data_store = MagicMock()
    coordinator.data_store.async_save = AsyncMock()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    coordinator.data_store.async_save.reset_mock()

    fake_client.async_get_grades = AsyncMock(return_value=None)
    fake_client.async_get_messages = AsyncMock(return_value=[_msg(1)])
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.consume_pending_event("new_message")["href"] == "m1"
    coordinator.data_store.async_save.assert_called_once()
    assert coordinator.data["grades"]  # oceny z cache


async def test_grades_none_branch_clears_first_run_and_seeds(hass, fake_client) -> None:
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    coordinator.data = {"grades": [], "messages": []}
    coordinator.data_store = MagicMock()
    coordinator.data_store.async_save = AsyncMock()
    fake_client.async_get_grades = AsyncMock(return_value=None)
    fake_client.async_get_messages = AsyncMock(return_value=[_msg(1)])

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator._first_run is False
    assert "messages" in coordinator._seeded
    assert "grades" not in coordinator._seeded
    assert "behavior" not in coordinator._seeded
    assert coordinator.consume_pending_event("new_message") is None  # seed only
    assert "messages" in coordinator.data_store.async_save.call_args.kwargs["seeded"]


# ---------------------------------------------------------------------------
# 9. Cykle bez logowania nie liczą się do "biblioteka przestarzala"
# ---------------------------------------------------------------------------


async def _all_none(fake_client) -> None:
    for name in (
        "student_information", "grades", "messages", "schedule_events",
        "timetable_events", "attendance", "homework", "announcements", "notes",
        "attendance_stats", "completed_lessons",
    ):
        setattr(fake_client, f"async_get_{name}", AsyncMock(return_value=None))


async def test_login_skipped_cycles_do_not_raise_lib_outdated(
    hass, fake_client, mock_config_entry
) -> None:
    mock_config_entry.add_to_hass(hass)
    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, config_entry=mock_config_entry
    )
    await coordinator.async_refresh()
    await _all_none(fake_client)
    fake_client.take_login_skipped = MagicMock(return_value=True)

    for _ in range(7):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert coordinator._consecutive_total_failures == 0
    assert ir.async_get(hass).async_get_issue(
        DOMAIN, coordinator._issue_id(ISSUE_LIB_OUTDATED)
    ) is None


async def test_real_failures_still_count(hass, fake_client, mock_config_entry) -> None:
    mock_config_entry.add_to_hass(hass)
    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, config_entry=mock_config_entry
    )
    await coordinator.async_refresh()
    await _all_none(fake_client)
    fake_client.take_login_skipped = MagicMock(return_value=False)

    for _ in range(5):
        await coordinator.async_refresh()

    assert coordinator._consecutive_total_failures == 5


# ---------------------------------------------------------------------------
# 10. Po pierwszym odrzuceniu hasla nastepny refresh w oknie backoffu
# ---------------------------------------------------------------------------


async def test_next_refresh_scheduled_at_credential_retry(hass, fake_client) -> None:
    fake_client.credential_retry_delay = MagicMock(return_value=312.0)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)

    with patch("custom_components.librus_apix.coordinator.async_call_later") as call_later:
        coordinator.schedule_next_refresh()

    assert call_later.call_args.args[1] == 312.0


async def test_next_refresh_normal_without_pending_rejection(hass, fake_client) -> None:
    fake_client.credential_retry_delay = MagicMock(return_value=None)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)

    with patch("custom_components.librus_apix.coordinator.async_call_later") as call_later:
        coordinator.schedule_next_refresh()

    assert call_later.call_args.args[1] > 600
