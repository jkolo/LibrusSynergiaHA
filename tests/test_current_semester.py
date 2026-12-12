"""Semestr: wrzesien-styczen = 1, luty-sierpien = 2 (jedna regula w calej integracji)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.librus_apix import _current_semester
from custom_components.librus_apix.coordinator import LibrusDataUpdateCoordinator
from custom_components.librus_apix.sensor import LibrusSubjectAverageSensor

EXPECTED = {1: 1, 2: 2, 3: 2, 4: 2, 5: 2, 6: 2, 7: 2, 8: 2, 9: 1, 10: 1, 11: 1, 12: 1}


@pytest.mark.parametrize(("month", "semester"), sorted(EXPECTED.items()))
def test_current_semester_for_every_month(freezer, month, semester):
    freezer.move_to(f"2027-{month:02d}-15 10:00:00")
    assert _current_semester() == semester


@pytest.mark.parametrize(("month", "semester"), sorted(EXPECTED.items()))
async def test_coordinator_uses_the_same_rule(hass, freezer, month, semester):
    freezer.move_to(f"2027-{month:02d}-15 10:00:00")
    client = MagicMock()
    client.username = "u"
    client.async_authenticate = AsyncMock(return_value=True)
    client.async_get_student_information = AsyncMock(return_value=MagicMock())
    client.async_get_grades = AsyncMock(return_value=[])
    for name in ("messages", "schedule_events", "timetable_events", "attendance", "homework",
                 "notes", "completed_lessons", "announcements"):
        setattr(client, f"async_get_{name}", AsyncMock(return_value=[]))
    client.async_get_behavior = AsyncMock(return_value={})
    client.async_get_librus_averages = AsyncMock(return_value={})
    client.async_get_attendance_stats = AsyncMock(return_value=None)
    coordinator = LibrusDataUpdateCoordinator(hass, client)
    await coordinator.async_refresh()
    assert coordinator.data["current_semester"] == semester


async def test_january_keeps_semester_one_grades_and_librus_average(hass, freezer):
    """W styczniu oceny sem. 1 zostaja, a `librus_average` bierze okres 1."""
    freezer.move_to("2027-01-15 10:00:00")
    client = MagicMock()
    client.username = "u"
    client.async_authenticate = AsyncMock(return_value=True)
    client.async_get_student_information = AsyncMock(return_value=MagicMock())
    client.async_get_grades = AsyncMock(return_value=[
        {"subject": "matematyka", "grade": "5", "date": "2026-11-01", "category": "k",
         "teacher": "t", "semester": 1, "type": "numeric"},
    ])
    for name in ("messages", "schedule_events", "timetable_events", "attendance", "homework",
                 "notes", "completed_lessons", "announcements"):
        setattr(client, f"async_get_{name}", AsyncMock(return_value=[]))
    client.async_get_behavior = AsyncMock(return_value={})
    client.async_get_librus_averages = AsyncMock(
        return_value={"matematyka": {"1": 4.6, "2": None, "0": 4.6}}
    )
    client.async_get_attendance_stats = AsyncMock(return_value=None)
    coordinator = LibrusDataUpdateCoordinator(hass, client)
    await coordinator.async_refresh()

    assert coordinator.data["current_semester"] == 1
    assert [g["grade"] for g in coordinator.data["grades_by_subject"]["matematyka"]] == ["5"]
    sensor = LibrusSubjectAverageSensor(coordinator, "matematyka", MagicMock(entry_id="e"))
    assert sensor.extra_state_attributes["librus_average"] == 4.6
