"""Tests for the Librus APIX DataUpdateCoordinator."""

from __future__ import annotations

from .event_helpers import last_event

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.librus_apix import LibrusAuthError
from custom_components.librus_apix.const import DOMAIN
from custom_components.librus_apix.coordinator import (
    ISSUE_AUTH_FAILED,
    ISSUE_LIB_OUTDATED,
    LibrusDataUpdateCoordinator,
)


@pytest.fixture
def fake_client(mock_student_info):
    """Minimal fake LibrusApiClient."""
    client = MagicMock()
    client.username = "test_user"
    client.async_authenticate = AsyncMock(return_value=True)
    client.async_get_student_information = AsyncMock(return_value=mock_student_info)
    client.async_get_grades = AsyncMock(return_value=[
        {
            "subject": "Matematyka",
            "grade": "5",
            "date": "2025-09-15",
            "category": "Sprawdzian",
            "teacher": "Anna",
            "semester": 1,
            "type": "numeric",
        },
        {
            "subject": "Polski",
            "grade": "4+",
            "date": "2025-09-10",
            "category": "Kartkowka",
            "teacher": "Marek",
            "semester": 1,
            "type": "numeric",
        },
    ])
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


async def test_first_refresh_seeds_seen_sets(hass: HomeAssistant, fake_client):
    """Pierwszy refresh nie wysyla eventow, tylko zapamietuje stan."""
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    # Pierwszy run = seed only, kolejka pending events pusta.
    assert last_event(coordinator, "new_grade") is None
    assert last_event(coordinator, "new_message") is None
    assert last_event(coordinator, "new_exam") is None
    assert last_event(coordinator, "new_announcement") is None
    assert last_event(coordinator, "new_absence") is None
    # Ale dane sa: 2 oceny, 2 przedmioty.
    assert len(coordinator.data["grades"]) == 2
    assert "Matematyka" in coordinator.data["grades_by_subject"]
    assert "Polski" in coordinator.data["grades_by_subject"]


async def test_second_refresh_enqueues_pending_event_for_new_grade(
    hass: HomeAssistant, fake_client
):
    """Druga aktualizacja z nowa ocena wstawia payload do _pending_events.

    BREAKING (v3.0): bus eventy `librus_apix_*` znikneły. Nowa ocena trafia
    do kolejki `_pending_events["new_grade"]`, ktora konsumuje event entity.
    """
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    # Dorzuc nowa ocene do drugiego refresha.
    fake_client.async_get_grades = AsyncMock(return_value=[
        {
            "subject": "Matematyka",
            "grade": "5",
            "date": "2025-09-15",
            "category": "Sprawdzian",
            "teacher": "Anna",
            "semester": 1,
            "type": "numeric",
        },
        {
            "subject": "Polski",
            "grade": "4+",
            "date": "2025-09-10",
            "category": "Kartkowka",
            "teacher": "Marek",
            "semester": 1,
            "type": "numeric",
        },
        {
            "subject": "Historia",
            "grade": "6",
            "date": "2025-09-20",
            "category": "Kartkowka",
            "teacher": "Pawel",
            "semester": 1,
            "type": "numeric",
        },
    ])

    # Bus event NIE powinien firowac (clean break).
    bus_fired: list = []
    hass.bus.async_listen_once(
        "librus_apix_new_grade", lambda e: bus_fired.append(e.data)
    )

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert bus_fired == []  # legacy bus event removed
    payload = last_event(coordinator, "new_grade")
    assert payload is not None
    assert payload["subject"] == "Historia"
    assert payload["grade"] == "6"
    # Drugi consume zwraca None — kolejka jednorazowego użytku.
    assert last_event(coordinator, "new_grade") is None


async def test_grades_none_uses_cache(hass: HomeAssistant, fake_client):
    """Jesli kolejny fetch ocen zwroci None, koordynator uzywa cache zamiast fail."""
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success is True

    fake_client.async_get_grades = AsyncMock(return_value=None)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    # Refresh sukces — cache podstawiony.
    assert coordinator.last_update_success is True
    assert len(coordinator.data["grades"]) == 2


async def test_first_refresh_fail_then_recovery(hass: HomeAssistant, fake_client):
    """Pierwszy refresh z grades=None i pustym cache → UpdateFailed."""
    fake_client.async_get_grades = AsyncMock(return_value=None)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.last_update_success is False


async def test_repair_issue_lib_outdated_after_threshold(
    hass: HomeAssistant, fake_client, mock_config_entry
):
    """5 kolejnych refresh-y gdzie KAŻDY endpoint zwraca None → repair issue."""
    mock_config_entry.add_to_hass(hass)
    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, config_entry=mock_config_entry
    )
    # Pierwszy refresh — happy path, by ominąć grades-None branch.
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    # Symuluj pełną niedostępność API: każdy endpoint zwraca None.
    fake_client.async_get_student_information = AsyncMock(return_value=None)
    fake_client.async_get_grades = AsyncMock(return_value=None)
    fake_client.async_get_messages = AsyncMock(return_value=None)
    fake_client.async_get_schedule_events = AsyncMock(return_value=None)
    fake_client.async_get_timetable_events = AsyncMock(return_value=None)
    fake_client.async_get_attendance = AsyncMock(return_value=None)
    fake_client.async_get_homework = AsyncMock(return_value=None)
    fake_client.async_get_announcements = AsyncMock(return_value=None)
    fake_client.async_get_notes = AsyncMock(return_value=None)
    fake_client.async_get_attendance_stats = AsyncMock(return_value=None)
    fake_client.async_get_completed_lessons = AsyncMock(return_value=None)

    issue_id = coordinator._issue_id(ISSUE_LIB_OUTDATED)
    registry = ir.async_get(hass)

    # 4 kolejne fail-e — issue jeszcze NIE powinien istnieć.
    for _ in range(4):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue_id) is None

    # 5-ty fail — issue pojawia się.
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.severity == ir.IssueSeverity.WARNING
    assert issue.translation_key == ISSUE_LIB_OUTDATED


async def test_repair_issue_lib_outdated_clears_on_recovery(
    hass: HomeAssistant, fake_client, mock_config_entry
):
    """Issue jest usuwane po powrocie do działającego API."""
    mock_config_entry.add_to_hass(hass)
    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, config_entry=mock_config_entry
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    # Wymuś issue: zwróć None ze wszystkiego 5 razy.
    fake_client.async_get_student_information = AsyncMock(return_value=None)
    fake_client.async_get_grades = AsyncMock(return_value=None)
    fake_client.async_get_messages = AsyncMock(return_value=None)
    fake_client.async_get_schedule_events = AsyncMock(return_value=None)
    fake_client.async_get_timetable_events = AsyncMock(return_value=None)
    fake_client.async_get_attendance = AsyncMock(return_value=None)
    fake_client.async_get_homework = AsyncMock(return_value=None)
    fake_client.async_get_announcements = AsyncMock(return_value=None)
    fake_client.async_get_notes = AsyncMock(return_value=None)
    fake_client.async_get_attendance_stats = AsyncMock(return_value=None)
    fake_client.async_get_completed_lessons = AsyncMock(return_value=None)
    for _ in range(5):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    issue_id = coordinator._issue_id(ISSUE_LIB_OUTDATED)
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, issue_id) is not None

    # API wraca: student_info != None → wszystkie endpointy nie są None →
    # licznik resetuje się i issue znika.
    fake_client.async_get_student_information = AsyncMock(
        return_value=MagicMock(name="recovered", lucky_number=7, class_name="5A",
                               number="12", tutor="A", school="SP1")
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert registry.async_get_issue(DOMAIN, issue_id) is None


async def test_random_order_uses_injected_rng(
    hass: HomeAssistant, fake_client, monkeypatch
):
    """Coordinator z deterministycznym Random(42) odpala fetchery w predictable kolejnosci."""
    import random as _random

    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, rng=_random.Random(42)
    )

    # Track call order via spy on each fetcher.
    call_order: list[str] = []

    async def _record(name: str, original):
        async def wrapper(*args, **kwargs):
            call_order.append(name)
            return await original(*args, **kwargs)
        return wrapper

    fake_client.async_get_student_information = await _record(
        "student_info", fake_client.async_get_student_information
    )
    fake_client.async_get_grades = await _record("grades", fake_client.async_get_grades)
    fake_client.async_get_messages = await _record("messages", fake_client.async_get_messages)
    fake_client.async_get_schedule_events = await _record(
        "schedule", fake_client.async_get_schedule_events
    )
    fake_client.async_get_timetable_events = await _record(
        "timetable", fake_client.async_get_timetable_events
    )
    fake_client.async_get_attendance = await _record(
        "attendance", fake_client.async_get_attendance
    )
    fake_client.async_get_announcements = await _record(
        "announcements", fake_client.async_get_announcements
    )
    fake_client.async_get_homework = await _record(
        "homework", fake_client.async_get_homework
    )

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    natural = ["student_info", "grades", "messages", "schedule", "timetable",
               "attendance", "announcements", "homework"]
    # Each fetcher called exactly once.
    assert sorted(call_order) == sorted(natural)
    # Order is NOT the natural dict order — the shuffle should produce
    # something different.
    assert call_order != natural


async def test_pause_invoked_between_endpoints(hass: HomeAssistant, fake_client):
    """Po kazdym z pierwszych N-1 endpointow leci asyncio.sleep z jitter pause.

    Pauzy są pomijane podczas _first_run (inicjalny setup, by nie przekroczyć
    60-sekundowego limitu HA). Dopiero od drugiego refreshu jitter jest aktywny.
    """
    import random as _random
    from unittest.mock import patch

    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, rng=_random.Random(42)
    )

    # Count only the calls our coordinator makes (deterministic 0.0001 from
    # the jitter_pause_seconds patch in the autouse fixture). Other library
    # code may also call asyncio.sleep, so we filter by argument.
    pause_seconds: list[float] = []
    real_sleep = asyncio.sleep

    async def spy_sleep(seconds, *args, **kwargs):
        # Sentinel value 0.0001 from the no_human_pauses fixture marks
        # our coordinator's inter-fetch pauses; ignore other sleeps.
        if seconds == 0.0001:
            pause_seconds.append(seconds)
        return await real_sleep(seconds, *args, **kwargs)

    with patch(
        "custom_components.librus_apix.coordinator.asyncio.sleep", spy_sleep
    ):
        # First refresh: _first_run=True → jitter pomijany (HA 60s setup limit)
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert len(pause_seconds) == 0, "first_run nie powinien miec pauz"

        # Second refresh: _first_run=False → jitter aktywny
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    # 11 fetcherow → 10 pauz między nimi.
    assert len(pause_seconds) == 10


async def test_schedule_next_refresh_uses_async_call_later(
    hass: HomeAssistant, fake_client
):
    """schedule_next_refresh wola async_call_later z delay z next_run_delay."""
    import random as _random
    from unittest.mock import patch

    from freezegun import freeze_time

    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, rng=_random.Random(42)
    )

    # Freeze on a typical school day (Tuesday) so the off-school multiplier
    # path doesn't kick in and broaden the expected delay range.
    with freeze_time("2026-05-12 10:00:00"):
        with patch(
            "custom_components.librus_apix.coordinator.async_call_later"
        ) as call_later:
            coordinator.schedule_next_refresh()

    assert call_later.called
    args = call_later.call_args.args
    # Sygnatura: async_call_later(hass, delay_seconds, callback).
    assert args[0] is hass
    delay = args[1]
    # Default base 120 min × ±25 % jitter → [90, 150] min.
    assert 90 * 60 <= delay <= 150 * 60


async def test_schedule_uses_off_school_multiplier_on_saturday(
    hass: HomeAssistant, fake_client
):
    """Sobota + pusty schedule → delay liczony z off_school_multiplier."""
    import random as _random
    from datetime import datetime
    from unittest.mock import patch

    from freezegun import freeze_time

    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, rng=_random.Random(42)
    )

    # 2026-05-09 is a Saturday — empty schedule fallback to weekend.
    with freeze_time("2026-05-09 10:00:00"):
        with patch(
            "custom_components.librus_apix.coordinator.async_call_later"
        ) as call_later:
            coordinator.schedule_next_refresh()

    delay = call_later.call_args.args[1]
    # Off-school: base 120 × 6 = 720 min ± 25 % → [540, 900] min.
    assert 540 * 60 <= delay <= 900 * 60


async def test_schedule_uses_school_day_when_weekday_no_event(
    hass: HomeAssistant, fake_client
):
    """Wtorek + brak eventu day_off → delay normalny szkolny."""
    import random as _random
    from unittest.mock import patch

    from freezegun import freeze_time

    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, rng=_random.Random(42)
    )

    # 2026-05-12 is a Tuesday.
    with freeze_time("2026-05-12 10:00:00"):
        with patch(
            "custom_components.librus_apix.coordinator.async_call_later"
        ) as call_later:
            coordinator.schedule_next_refresh()

    delay = call_later.call_args.args[1]
    # School day: 120 min ± 25 % → [90, 150] min.
    assert 90 * 60 <= delay <= 150 * 60


async def test_schedule_uses_off_school_when_event_marks_day_off(
    hass: HomeAssistant, fake_client
):
    """Wtorek z eventem is_day_off=True na dzis → off-school multiplier."""
    import random as _random
    from unittest.mock import patch

    from freezegun import freeze_time

    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, rng=_random.Random(42)
    )
    # Pre-seed coordinator.data with a day-off event for today.
    coordinator.data = {
        "schedule": [
            {
                "date": "2026-05-12",
                "is_day_off": True,
                "title": "Dzień wolny od zajęć",
                "subject": "",
            }
        ]
    }

    with freeze_time("2026-05-12 10:00:00"):
        with patch(
            "custom_components.librus_apix.coordinator.async_call_later"
        ) as call_later:
            coordinator.schedule_next_refresh()

    delay = call_later.call_args.args[1]
    assert 540 * 60 <= delay <= 900 * 60


async def test_async_shutdown_cancels_pending_refresh(
    hass: HomeAssistant, fake_client
):
    """async_shutdown anuluje zaplanowany async_call_later."""
    import random as _random
    from unittest.mock import MagicMock, patch

    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, rng=_random.Random(42)
    )

    cancel_handle = MagicMock()
    with patch(
        "custom_components.librus_apix.coordinator.async_call_later",
        return_value=cancel_handle,
    ):
        coordinator.schedule_next_refresh()
        assert coordinator._unsub_next is cancel_handle

        await coordinator.async_shutdown()

    cancel_handle.assert_called_once()
    assert coordinator._unsub_next is None


async def test_repair_issue_auth_failed_on_libraryauth_error(
    hass: HomeAssistant, fake_client, mock_config_entry
):
    """LibrusAuthError podczas refresh → ConfigEntryAuthFailed + repair issue."""
    mock_config_entry.add_to_hass(hass)
    fake_client.async_get_student_information = AsyncMock(
        side_effect=LibrusAuthError("token persisted")
    )
    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, config_entry=mock_config_entry
    )

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    issue_id = coordinator._issue_id(ISSUE_AUTH_FAILED)
    registry = ir.async_get(hass)
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.severity == ir.IssueSeverity.ERROR
    assert issue.translation_key == ISSUE_AUTH_FAILED


# ---------------------------------------------------------------------------
# Homework + schedule events (v4.0)
# ---------------------------------------------------------------------------


def _homework(
    subject: str = "Matematyka", due: str = "2026-10-02", href: str = "1"
) -> dict:
    return {
        "subject": subject, "category": "Zadanie domowe", "teacher": "Anna",
        "topic": "Funkcje", "task_date": "2026-09-25", "due_date": due,
        "due_date_raw": f"{due} piątek", "days_until": 7, "href": href,
    }


def _merged_homework(**over) -> dict:
    """`_homework()` po scaleniu (bez gateway): znormalizowane id + zrodlo HTML."""
    return {**_homework(), "id": "1", "source": "html", **over}


def _schedule_event(title: str = "Wycieczka", date: str = "2026-10-05") -> dict:
    return {
        "title": title, "subject": "", "category": "", "date": date,
        "hour": "", "weekday": "poniedziałek", "description": "Kraków",
        "teacher": "Anna", "event_type": "other", "is_exam": False,
        "is_day_off": False, "days_until": 10,
    }


async def test_homework_in_data_and_first_run_seeds_only(
    hass: HomeAssistant, fake_client
):
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_schedule_event()]
    )
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.data["homework"] == [_merged_homework()]
    assert last_event(coordinator, "new_homework") is None
    assert last_event(coordinator, "new_schedule_event") is None


async def test_new_homework_enqueues_event(hass: HomeAssistant, fake_client, set_now):
    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    fake_client.async_get_homework = AsyncMock(
        return_value=[_homework(), _homework("Polski", "2026-10-03", "2")]
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    payload = last_event(coordinator, "new_homework")
    assert payload == {
        "subject": "Polski",
        "category": "Zadanie domowe",
        "teacher": "Anna",
        "topic": "Funkcje",
        "content": "",
        "task_date": "2026-09-25",
        "due_date": "2026-10-03",
        "days_until": 3,
    }


async def test_new_schedule_event_enqueues_event(hass: HomeAssistant, fake_client, set_now):
    set_now("2026-09-30 12:00:00")
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_schedule_event()]
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    payload = last_event(coordinator, "new_schedule_event")
    assert payload is not None
    assert payload["title"] == "Wycieczka"
    assert payload["description"] == "Kraków"
    assert payload["event_type"] == "other"
    assert payload["date"] == "2026-10-05"
    assert payload["days_until"] == 5


async def test_past_schedule_entry_does_not_emit_event(hass: HomeAssistant, fake_client, set_now):
    """Terminarz zawiera minione dni miesiaca — ich pojawienie sie to nie nowosc."""
    set_now("2026-09-30 12:00:00")
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    fake_client.async_get_schedule_events = AsyncMock(
        return_value=[_schedule_event(date="2026-09-02")]
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert last_event(coordinator, "new_schedule_event") is None


async def test_homework_none_keeps_cached(hass: HomeAssistant, fake_client):
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    fake_client.async_get_homework = AsyncMock(return_value=None)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.data["homework"] == [_merged_homework()]


async def test_upgrade_cache_without_homework_does_not_fire(
    hass: HomeAssistant, fake_client
):
    """Po aktualizacji z v3.x cache nie ma klucza `homework` — pierwsza
    lista zadań ma być tylko zapamiętana, bez eventu new_homework."""
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    # Symulacja cache-first startu z danymi v3.x (bez "homework").
    coordinator.data = {"grades": [], "messages": [], "schedule": []}
    coordinator._seed_seen_sets_from_data(coordinator.data)
    coordinator._first_run = False

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert last_event(coordinator, "new_homework") is None
    assert coordinator.data["homework"] == [_merged_homework()]

    # Kolejne nowe zadanie już normalnie emituje event.
    fake_client.async_get_homework = AsyncMock(
        return_value=[_homework(), _homework("Polski", "2026-10-03", "2")]
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert last_event(coordinator, "new_homework")["subject"] == "Polski"


def _assignment(id_: str = "1", **over) -> dict:
    a = {
        "id": id_, "topic": "Funkcje", "content": "Zrob zadania 1-5 ze strony 40.",
        "subject": "Matematyka", "category": "Zadanie domowe", "teacher": "Anna",
        "task_date": "2026-09-25", "due_date": "2026-10-02", "read": False,
    }
    a.update(over)
    return a


async def _refresh(hass, coordinator):
    await coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_homework_gets_content_from_gateway(hass: HomeAssistant, fake_client, set_now):
    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(
        return_value=[_assignment("1"), _assignment("7", due_date="2026-10-10", topic="Tylko GW")]
    )
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await _refresh(hass, coordinator)

    by_id = {h["id"]: h for h in coordinator.data["homework"]}
    assert by_id["1"]["content"] == "Zrob zadania 1-5 ze strony 40."
    assert by_id["1"]["source"] == "gateway"
    assert by_id["7"]["source"] == "gateway" and by_id["7"]["topic"] == "Tylko GW"


async def test_homework_gateway_blocked_account_stays_html(
    hass: HomeAssistant, fake_client, set_now
):
    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(return_value=[])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await _refresh(hass, coordinator)

    assert coordinator.data["homework"] == [_merged_homework()]


async def test_homework_gateway_none_keeps_previous_content(
    hass: HomeAssistant, fake_client, set_now
):
    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(return_value=[_assignment("1")])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await _refresh(hass, coordinator)

    fake_client.async_get_homework_assignments = AsyncMock(return_value=None)
    await _refresh(hass, coordinator)

    item = coordinator.data["homework"][0]
    assert item["content"] == "Zrob zadania 1-5 ze strony 40."
    assert item["source"] == "gateway"
    assert "homework" in coordinator._seeded  # gateway None nie psuje seedowania


async def test_homework_html_failure_keeps_cache_and_skips_gateway(
    hass: HomeAssistant, fake_client, set_now
):
    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(return_value=[_assignment("1")])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await _refresh(hass, coordinator)

    fake_client.async_get_homework = AsyncMock(return_value=None)
    fake_client.async_get_homework_assignments.reset_mock()
    await _refresh(hass, coordinator)

    assert coordinator.data["homework"][0]["content"]
    fake_client.async_get_homework_assignments.assert_not_called()


async def test_homework_kill_switch_does_not_call_gateway(
    hass: HomeAssistant, fake_client, set_now, monkeypatch
):
    import custom_components.librus_apix.coordinator as coord_module

    monkeypatch.setattr(coord_module, "_HOMEWORK_GATEWAY_ENABLED", False)
    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(return_value=[_assignment("1")])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await _refresh(hass, coordinator)

    fake_client.async_get_homework_assignments.assert_not_called()
    assert coordinator.data["homework"] == [_merged_homework()]


async def test_homework_retitle_is_not_a_new_event(hass: HomeAssistant, fake_client, set_now):
    """Klucz zadania to id, nie temat: przemianowanie nie daje new_homework."""
    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await _refresh(hass, coordinator)

    retitled = {**_homework(), "topic": "Funkcje - poprawione", "due_date_raw": "2026-10-02 pt"}
    fake_client.async_get_homework = AsyncMock(return_value=[retitled])
    await _refresh(hass, coordinator)
    assert last_event(coordinator, "new_homework") is None


async def test_new_homework_event_carries_short_content(
    hass: HomeAssistant, fake_client, set_now
):
    set_now("2026-09-30 12:00:00")
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await _refresh(hass, coordinator)

    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(
        return_value=[_assignment("1", content="x" * 900)]
    )
    await _refresh(hass, coordinator)

    payload = last_event(coordinator, "new_homework")
    assert len(payload["content"]) == 500 and payload["content"].endswith("…")


async def test_homework_stats_log_has_counts_only(
    hass: HomeAssistant, fake_client, set_now, caplog
):
    import logging

    set_now("2026-09-30 12:00:00")
    secret = "TAJNA-TRESC-ZADANIA"
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(
        return_value=[
            _assignment("1", content=secret),
            _assignment("7", due_date="2026-10-10", content=secret),
        ]
    )
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    with caplog.at_level(logging.DEBUG, logger="custom_components.librus_apix"):
        await _refresh(hass, coordinator)

    lines = [r.getMessage() for r in caplog.records if "Homework gateway" in r.getMessage()]
    assert lines == ["Homework gateway: matched=1 gateway_only=1 html_only=0 unread=2"]
    assert secret not in caplog.text


def _hw_events(coordinator) -> list[dict]:
    return coordinator.consume_pending_events("new_homework")


async def test_blocked_gateway_keeps_gateway_only_items_without_refiring(
    hass: HomeAssistant, fake_client, set_now
):
    """(A) blokada modulu nie moze wyrzucic pozycji tylko-z-gateway z listy ani ze
    zbioru widzianych — po odblokowaniu nie wracaja jako nowe."""
    from custom_components.librus_apix.homework_merge import GATEWAY_BLOCKED

    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    gw = [_assignment("1"), _assignment("7", due_date="2026-10-10", topic="Tylko GW")]
    fake_client.async_get_homework_assignments = AsyncMock(return_value=gw)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await _refresh(hass, coordinator)  # seed
    await _refresh(hass, coordinator)
    assert _hw_events(coordinator) == []

    fake_client.async_get_homework_assignments = AsyncMock(return_value=GATEWAY_BLOCKED)
    await _refresh(hass, coordinator)
    ids = {h["id"] for h in coordinator.data["homework"]}
    assert ids == {"1", "7"}  # pozycja tylko-z-gateway przetrwala blokade
    assert _hw_events(coordinator) == []

    fake_client.async_get_homework_assignments = AsyncMock(return_value=gw)
    await _refresh(hass, coordinator)
    assert _hw_events(coordinator) == []


async def test_gateway_unanswered_in_seeding_cycle_does_not_fire_later(
    hass: HomeAssistant, fake_client, set_now
):
    """(B) pierwszy cykl bez odpowiedzi gateway; kolejny z gateway-only tylko
    seeduje pozycje tylko-z-gateway, dopiero nastepne nowe daja zdarzenie."""
    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(return_value=None)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await _refresh(hass, coordinator)  # seed z samego HTML

    gw = [_assignment("1"), _assignment("7", due_date="2026-10-10")]
    fake_client.async_get_homework_assignments = AsyncMock(return_value=gw)
    await _refresh(hass, coordinator)
    assert _hw_events(coordinator) == []  # pierwsza odpowiedz gateway: tylko seed
    assert "homework_gateway" in coordinator._seeded

    gw2 = gw + [_assignment("8", due_date="2026-10-11", topic="Nowe")]
    fake_client.async_get_homework_assignments = AsyncMock(return_value=gw2)
    await _refresh(hass, coordinator)
    events = _hw_events(coordinator)
    assert [e["topic"] for e in events] == ["Nowe"]


async def test_kill_switch_over_several_cycles_is_pure_html(
    hass: HomeAssistant, fake_client, set_now, monkeypatch
):
    import custom_components.librus_apix.coordinator as coord_module

    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(
        return_value=[_assignment("1"), _assignment("7", due_date="2026-10-10")]
    )
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await _refresh(hass, coordinator)
    assert {h["id"] for h in coordinator.data["homework"]} == {"1", "7"}

    monkeypatch.setattr(coord_module, "_HOMEWORK_GATEWAY_ENABLED", False)
    for _ in range(3):
        await _refresh(hass, coordinator)
        assert coordinator.data["homework"] == [_merged_homework()]  # zero duchow


async def test_misaligned_gateway_ids_keep_html_only(
    hass: HomeAssistant, fake_client, set_now, caplog
):
    import logging

    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(
        return_value=[_assignment("900"), _assignment("901", due_date="2026-10-10")]
    )
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    with caplog.at_level(logging.DEBUG, logger="custom_components.librus_apix"):
        await _refresh(hass, coordinator)
        await _refresh(hass, coordinator)
    assert coordinator.data["homework"] == [_merged_homework()]
    assert _hw_events(coordinator) == []
    assert "ids not aligned" in caplog.text


async def test_blocked_gateway_logs_unavailable_without_counters(
    hass: HomeAssistant, fake_client, set_now, caplog
):
    import logging

    from custom_components.librus_apix.homework_merge import GATEWAY_BLOCKED

    set_now("2026-09-30 12:00:00")
    fake_client.async_get_homework = AsyncMock(return_value=[_homework()])
    fake_client.async_get_homework_assignments = AsyncMock(return_value=GATEWAY_BLOCKED)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    with caplog.at_level(logging.DEBUG, logger="custom_components.librus_apix"):
        await _refresh(hass, coordinator)
    text = caplog.text
    assert "Homework gateway: blocked/unavailable" in text
    assert "matched=" not in text
    assert coordinator.data["homework"] == [_merged_homework()]


# ---------------------------------------------------------------------------
# Uwagi (notes)
# ---------------------------------------------------------------------------


def _note(note_id: int = 1, kind: str = "negative") -> dict:
    return {
        "id": note_id, "date": "2026-10-01", "text": "Rozmowy na lekcji.",
        "kind": kind, "category": "Zachowanie", "teacher": "Jan Nowak",
    }


async def test_notes_in_data_and_first_run_seeds_only(hass: HomeAssistant, fake_client):
    fake_client.async_get_notes = AsyncMock(return_value=[_note()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.data["notes"] == [_note()]
    assert last_event(coordinator, "new_note") is None


async def test_new_note_enqueues_event(hass: HomeAssistant, fake_client):
    fake_client.async_get_notes = AsyncMock(return_value=[_note()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    fake_client.async_get_notes = AsyncMock(return_value=[_note(2, "positive"), _note()])
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert last_event(coordinator, "new_note") == _note(2, "positive")


async def test_notes_none_keeps_cached(hass: HomeAssistant, fake_client):
    fake_client.async_get_notes = AsyncMock(return_value=[_note()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    fake_client.async_get_notes = AsyncMock(return_value=None)
    fake_client.async_get_attendance_stats = AsyncMock(return_value=None)
    fake_client.async_get_completed_lessons = AsyncMock(return_value=None)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.data["notes"] == [_note()]


async def test_upgrade_cache_without_notes_does_not_fire(hass: HomeAssistant, fake_client):
    """Cache sprzed uwag nie ma klucza `notes` — pierwsza lista tylko seeduje."""
    fake_client.async_get_notes = AsyncMock(return_value=[_note()])
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)
    coordinator.data = {"grades": [], "messages": [], "schedule": [], "homework": []}
    coordinator._seed_seen_sets_from_data(coordinator.data)
    coordinator._first_run = False

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert last_event(coordinator, "new_note") is None


async def test_coordinator_marks_timetable_in_both_result_branches(hass, fake_client):
    schedule = [{
        "date": "2099-01-05", "title": "Ferie", "subject": "", "is_day_off": True,
        "is_exam": False, "event_type": "day_off",
    }]
    timetable = [{"date": "2099-01-05", "lesson_number": 1}, {"date": "2099-01-06", "lesson_number": 1}]
    fake_client.async_get_schedule_events = AsyncMock(return_value=schedule)
    fake_client.async_get_timetable_events = AsyncMock(return_value=timetable)
    coordinator = LibrusDataUpdateCoordinator(hass, fake_client)

    await coordinator.async_refresh()
    assert [l["day_off"] for l in coordinator.data["timetable"]] == [True, False]

    # Oceny sie nie pobraly: galaz z cache, plan nadal oznaczony.
    fake_client.async_get_grades = AsyncMock(return_value=None)
    await coordinator.async_refresh()
    assert [l["day_off"] for l in coordinator.data["timetable"]] == [True, False]


async def test_repair_issue_after_three_parser_fallback_cycles(
    hass: HomeAssistant, fake_client, mock_config_entry
):
    """3 cykle z rzedu z parserem z biblioteki (plan/terminarz) = repair issue; czysty cykl go usuwa."""
    from custom_components.librus_apix.coordinator import ISSUE_PARSER_FALLBACK

    mock_config_entry.add_to_hass(hass)
    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, config_entry=mock_config_entry
    )
    issue_id = coordinator._issue_id(ISSUE_PARSER_FALLBACK)
    registry = ir.async_get(hass)

    fake_client.take_fallback = MagicMock(return_value={"timetable"})
    for _ in range(2):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue_id) is None

    await coordinator.async_refresh()
    await hass.async_block_till_done()
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == ISSUE_PARSER_FALLBACK

    fake_client.take_fallback = MagicMock(return_value=set())
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue_id) is None


async def test_fallback_streak_is_broken_by_a_clean_cycle(
    hass: HomeAssistant, fake_client, mock_config_entry
):
    from custom_components.librus_apix.coordinator import ISSUE_PARSER_FALLBACK

    mock_config_entry.add_to_hass(hass)
    coordinator = LibrusDataUpdateCoordinator(
        hass, fake_client, config_entry=mock_config_entry
    )
    for returned in ({"schedule"}, {"schedule"}, set(), {"schedule"}, {"schedule"}):
        fake_client.take_fallback = MagicMock(return_value=returned)
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(
        DOMAIN, coordinator._issue_id(ISSUE_PARSER_FALLBACK)
    ) is None


async def test_weekend_refresh_lands_before_monday_morning(
    hass: HomeAssistant, fake_client, set_now
):
    """Sobota wieczor + 12 h * mnoznik nie moze ominac poniedzialkowego poranka."""
    import random as _random
    from datetime import timedelta
    from unittest.mock import patch

    from homeassistant.util import dt as dt_util

    set_now("2026-10-10 20:00:00")  # sobota
    for seed in range(30):
        coordinator = LibrusDataUpdateCoordinator(
            hass, fake_client, rng=_random.Random(seed)
        )
        with patch("custom_components.librus_apix.coordinator.async_call_later") as call_later:
            coordinator.schedule_next_refresh()
        delay = call_later.call_args.args[1]
        monday_7 = dt_util.now().replace(day=12, hour=7, minute=0, second=0, microsecond=0)
        assert dt_util.now() + timedelta(seconds=delay) <= monday_7 + timedelta(minutes=15)
