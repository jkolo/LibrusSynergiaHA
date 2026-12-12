"""Pytest fixtures for the Librus APIX integration."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.librus_apix.const import DOMAIN


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations defined in /tests/custom_components."""
    yield


@pytest.fixture(autouse=True)
def no_human_pauses():
    """Cut human-like pauses to ~0 s for fast tests.

    With the human-like sync feature each refresh inserts 3–15 s of pause
    between endpoint fetches. Tests would block for ~30–60 s; we patch
    `jitter_pause_seconds` in the coordinator module to return 0.0 so
    `asyncio.sleep(0)` is a real no-op (yields once, doesn't disrupt
    event loop scheduling like an AsyncMock would).
    """
    # Unique sentinel value lets tests filter for "our" pauses among any
    # other asyncio.sleep calls in the runtime.
    with patch(
        "custom_components.librus_apix.coordinator.jitter_pause_seconds",
        return_value=0.0001,
    ):
        yield


@pytest.fixture
def mock_student_info():
    """Return a fake student_information object (real StudentInformation dataclass)."""
    from librus_apix.student_information import StudentInformation

    return StudentInformation(
        name="Jan Kowalski",
        class_name="5A",
        number=12,
        tutor="Anna Nowak",
        school="SP 1",
        lucky_number=7,
    )


@pytest.fixture
def mock_librus_client(mock_student_info) -> Generator[MagicMock, None, None]:
    """Return a patched LibrusApiClient with happy-path returns."""
    with patch(
        "custom_components.librus_apix.LibrusApiClient", autospec=True
    ) as client_cls:
        instance = client_cls.return_value
        instance.username = "test_user"
        instance.async_authenticate = AsyncMock(return_value=True)
        instance.async_get_student_information = AsyncMock(return_value=mock_student_info)
        instance.async_get_grades = AsyncMock(return_value=[
            {
                "subject": "Matematyka",
                "grade": "5",
                "date": "2025-09-15",
                "category": "Sprawdzian",
                "teacher": "Anna Nowak",
                "semester": 1,
                "type": "numeric",
            },
        ])
        instance.async_get_messages = AsyncMock(return_value=[])
        instance.async_get_schedule_events = AsyncMock(return_value=[])
        instance.async_get_timetable_events = AsyncMock(return_value=[])
        instance.async_get_attendance = AsyncMock(return_value=[])
        instance.async_get_homework = AsyncMock(return_value=[])
        instance.async_get_notes = AsyncMock(return_value=[])
        instance.async_get_homework_assignments = AsyncMock(return_value=None)
        instance.async_get_behavior = AsyncMock(return_value={})
        instance.async_get_librus_averages = AsyncMock(return_value={})
        instance.async_get_completed_lessons = AsyncMock(return_value=[])
        instance.async_get_attendance_stats = AsyncMock(return_value=None)
        instance.async_get_announcements = AsyncMock(return_value=[])
        yield instance


@pytest.fixture
def mock_config_entry():
    """Return a MockConfigEntry for the integration."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    return MockConfigEntry(
        domain=DOMAIN,
        title="Librus APIX (test_user)",
        data={"username": "test_user", "password": "test_password"},
        unique_id="test_user",
    )


@pytest.fixture
def set_now():
    """Ustaw "teraz" HA (`dt_util.now`) bez zamrazania zegara petli zdarzen.

    `freezer` zamraza tez `time.monotonic`, wiec `asyncio.sleep` w cyklu
    koordynatora (pauzy miedzy fetcherami) wisialby. Zwraca funkcje, ktora
    mozna wolac wielokrotnie (np. "po polnocy").
    """
    from datetime import datetime

    from homeassistant.util import dt as dt_util

    state = {"now": None}
    real_now = dt_util.now

    def _now(time_zone=None):
        if state["now"] is None:
            return real_now(time_zone)
        return state["now"].astimezone(time_zone or dt_util.DEFAULT_TIME_ZONE)

    def _set(iso: str):
        value = datetime.fromisoformat(iso)
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
        state["now"] = value

    with patch("homeassistant.util.dt.now", _now):
        yield _set
