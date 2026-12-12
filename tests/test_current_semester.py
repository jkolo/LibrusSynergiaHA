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
    client.async_get_homework_assignments = AsyncMock(return_value=None)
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
    client.async_get_homework_assignments = AsyncMock(return_value=None)
    coordinator = LibrusDataUpdateCoordinator(hass, client)
    await coordinator.async_refresh()

    assert coordinator.data["current_semester"] == 1
    assert [g["grade"] for g in coordinator.data["grades_by_subject"]["matematyka"]] == ["5"]
    sensor = LibrusSubjectAverageSensor(coordinator, "matematyka", MagicMock(entry_id="e"))
    assert sensor.extra_state_attributes["librus_average"] == 4.6


# --- semestr zalezy tez od danych: oceny z semestru 2 => semestr 2 ---

from collections import defaultdict  # noqa: E402
from unittest.mock import patch  # noqa: E402

from librus_apix.grades import Gpa, Grade  # noqa: E402

from custom_components.librus_apix import LibrusApiClient  # noqa: E402


def _grade(semester):
    return Grade(
        "geografia", "4", True, "2027-01-10", "", "Ocena: 4\nPrzedmiot: geografia\n",
        semester, "k", "t", 1,
    )


def _numeric(*grades):
    sems = [defaultdict(list), defaultdict(list)]
    for g in grades:
        sems[g.semester - 1]["geografia"].append(g)
    return sems


@pytest.fixture
def client():
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._token = "fake"
    with patch.object(c, "_apply_headers"):
        yield c


async def _fetch(client, numeric, averages=None):
    empty = [defaultdict(list), defaultdict(list)]
    with patch(
        "custom_components.librus_apix.get_grades", return_value=(numeric, averages or {}, empty)
    ):
        return await client.async_get_grades()


async def test_january_with_semester_two_grades_is_semester_two(hass, client, freezer):
    freezer.move_to("2027-01-20 10:00:00")
    result = await _fetch(client, _numeric(_grade(1), _grade(2)))
    assert client.grades_semester == 2
    assert [g["semester"] for g in result] == [2]


async def test_january_with_semester_two_average_only_is_semester_two(hass, client, freezer):
    freezer.move_to("2027-01-20 10:00:00")
    averages = {"geografia": [Gpa(1, "4.0", "geografia"), Gpa(2, "3,5", "geografia")]}
    await _fetch(client, _numeric(_grade(1)), averages)
    assert client.grades_semester == 2


async def test_january_without_semester_two_data_is_semester_one(hass, client, freezer):
    freezer.move_to("2027-01-20 10:00:00")
    averages = {"geografia": [Gpa(1, "4.0", "geografia"), Gpa(2, "-", "geografia")]}
    result = await _fetch(client, _numeric(_grade(1)), averages)
    assert client.grades_semester == 1
    assert [g["semester"] for g in result] == [1]


async def test_semester_is_unknown_until_grades_are_fetched_and_after_failure(hass, client, freezer):
    freezer.move_to("2027-01-20 10:00:00")
    assert client.grades_semester is None
    await _fetch(client, _numeric(_grade(2)))
    assert client.grades_semester == 2
    with patch("custom_components.librus_apix.get_grades", side_effect=RuntimeError("boom")), patch.object(
        client, "async_authenticate", AsyncMock(return_value=True)
    ):
        assert await client.async_get_grades() is None
    assert client.grades_semester is None


async def test_coordinator_uses_the_semester_decided_by_the_grades_fetch(hass, freezer):
    freezer.move_to("2027-01-20 10:00:00")
    for decided, expected in ((2, 2), (None, 1)):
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
        client.async_get_homework_assignments = AsyncMock(return_value=None)
        client.grades_semester = decided
        coordinator = LibrusDataUpdateCoordinator(hass, client)
        await coordinator.async_refresh()
        assert coordinator.data["current_semester"] == expected
