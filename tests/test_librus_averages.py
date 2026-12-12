"""Srednie obliczone przez sam Librus (kolumny srednich na stronie ocen).

Stan sensorow srednich zostaje nasz; srednia Librusa jest atrybutem
`librus_average`. Port logiki z procaktomasz/LibrusSynergiaHA (ed2c58f).
"""

from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from librus_apix.grades import Gpa

from custom_components.librus_apix import LibrusApiClient, _librus_averages
from custom_components.librus_apix.coordinator import LibrusDataUpdateCoordinator
from custom_components.librus_apix.sensor import (
    LibrusSubjectAverageSensor,
    LibrusSubjectGradesSensor,
)


def _gpa(semester, value, subject="Matematyka"):
    return SimpleNamespace(semester=semester, gpa=value, subject=subject)


def test_averages_keep_all_three_periods_keyed_by_normalised_subject():
    averages = {
        " Matematyka ": [_gpa(1, "4.50"), _gpa(2, "-"), _gpa(0, "4.50")],
        "Religia": [_gpa(1, "4,92", "Religia"), _gpa(2, "5.00", "Religia"), _gpa(0, "4.96", "Religia")],
    }
    assert _librus_averages(averages) == {
        "matematyka": {"1": 4.5, "2": None, "0": 4.5},
        "religia": {"1": 4.92, "2": 5.0, "0": 4.96},
    }


@pytest.mark.parametrize("value", ["-", "", 0.0, "0.00", "abc", None, "7.5", " - "])
def test_averages_without_a_value_are_none(value):
    assert _librus_averages({"Matematyka": [_gpa(1, value)]}) == {"matematyka": {"1": None}}


def test_averages_missing_or_empty():
    assert _librus_averages(None) == {}
    assert _librus_averages({}) == {}


# --- bufor klienta (wzor `_behavior`) ---


@pytest.fixture
def client():
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._client.GRADES_URL = "https://synergia.librus.pl/przegladaj_oceny/uczen"
    c._client.post.return_value = MagicMock(text="<table></table>")
    c._token = "fake"
    with patch.object(c, "_apply_headers"):
        yield c


def _get_grades_with_averages(client, sort_by):
    client.post(client.GRADES_URL, data={})
    avg = defaultdict(list)
    avg["Matematyka"] = [Gpa(1, "4,50", "Matematyka"), Gpa(2, "-", "Matematyka"), Gpa(0, "4.50", "Matematyka")]
    return [defaultdict(list), defaultdict(list)], avg, [defaultdict(list), defaultdict(list)]


async def test_fetch_buffers_librus_averages_and_consumption_clears_it(hass, client):
    with patch("custom_components.librus_apix.get_grades", side_effect=_get_grades_with_averages):
        await client.async_get_grades()
    assert await client.async_get_librus_averages() == {
        "matematyka": {"1": 4.5, "2": None, "0": 4.5}
    }
    assert await client.async_get_librus_averages() is None


async def test_failed_grades_give_none(hass, client):
    with patch("custom_components.librus_apix.get_grades", side_effect=_get_grades_with_averages):
        await client.async_get_grades()

    async def _reauth():
        client._client = MagicMock()
        client._token = "fake"
        return True

    with patch("custom_components.librus_apix.get_grades", side_effect=RuntimeError("boom")), patch.object(
        client, "async_authenticate", AsyncMock(side_effect=_reauth)
    ):
        assert await client.async_get_grades() is None
    assert await client.async_get_librus_averages() is None


async def test_module_missing_gives_empty_dict(hass, client):
    from librus_apix.exceptions import TokenError

    with patch("custom_components.librus_apix.get_grades", side_effect=TokenError("Brak dostępu")), patch(
        "custom_components.librus_apix.get_student_information", return_value=MagicMock()
    ):
        assert await client.async_get_grades() == []
    assert await client.async_get_librus_averages() == {}


# --- koordynator ---


@pytest.fixture
def coord_client(mock_student_info):
    c = MagicMock()
    c.username = "u"
    c.async_authenticate = AsyncMock(return_value=True)
    c.async_get_student_information = AsyncMock(return_value=mock_student_info)
    c.async_get_grades = AsyncMock(return_value=[
        {"subject": "matematyka", "grade": "5", "date": "2026-10-01", "category": "k",
         "teacher": "t", "semester": 1, "type": "numeric"},
    ])
    for name in (
        "messages", "schedule_events", "timetable_events", "attendance", "homework",
        "notes", "completed_lessons", "announcements",
    ):
        setattr(c, f"async_get_{name}", AsyncMock(return_value=[]))
    c.async_get_behavior = AsyncMock(return_value={})
    c.async_get_attendance_stats = AsyncMock(return_value=None)
    c.async_get_homework_assignments = AsyncMock(return_value=None)
    c.async_get_librus_averages = AsyncMock(return_value={"matematyka": {"1": 4.5, "2": None, "0": 4.5}})
    return c


async def test_coordinator_exposes_librus_averages(hass, coord_client):
    coordinator = LibrusDataUpdateCoordinator(hass, coord_client)
    await coordinator.async_refresh()
    assert coordinator.data["librus_averages"] == {"matematyka": {"1": 4.5, "2": None, "0": 4.5}}


async def test_coordinator_keeps_cached_averages_when_grades_fail(hass, coord_client):
    coordinator = LibrusDataUpdateCoordinator(hass, coord_client)
    await coordinator.async_refresh()
    coord_client.async_get_librus_averages = AsyncMock(return_value=None)
    await coordinator.async_refresh()
    assert coordinator.data["librus_averages"]["matematyka"]["1"] == 4.5


async def test_coordinator_keeps_cached_averages_in_grades_failed_branch(hass, coord_client):
    coordinator = LibrusDataUpdateCoordinator(hass, coord_client)
    await coordinator.async_refresh()
    coord_client.async_get_grades = AsyncMock(return_value=None)
    coord_client.async_get_librus_averages = AsyncMock(return_value=None)
    await coordinator.async_refresh()
    assert coordinator.data["librus_averages"]["matematyka"]["1"] == 4.5


async def test_empty_averages_overwrite_the_cache(hass, coord_client):
    """`{}` = szkola nie pokazuje srednich — to poprawny wynik, nie awaria."""
    coordinator = LibrusDataUpdateCoordinator(hass, coord_client)
    await coordinator.async_refresh()
    coord_client.async_get_librus_averages = AsyncMock(return_value={})
    await coordinator.async_refresh()
    assert coordinator.data["librus_averages"] == {}


# --- sensory ---


def _data(librus_averages, semester=1):
    grades = [
        {"grade": "5", "date": "2026-10-01", "is_recent": False},
        {"grade": "4", "date": "2026-10-02", "is_recent": False},
    ]
    return {
        "grades_by_subject": {"matematyka": grades},
        "librus_averages": librus_averages,
        "current_semester": semester,
    }


def _sensor(cls, data):
    coordinator = MagicMock()
    coordinator.data = data
    return cls(coordinator, "matematyka", MagicMock(entry_id="e"))


@pytest.mark.parametrize("cls", [LibrusSubjectGradesSensor, LibrusSubjectAverageSensor])
def test_sensors_expose_librus_average_without_changing_state(cls):
    sensor = _sensor(cls, _data({"matematyka": {"1": 4.8, "2": None, "0": 4.8}}))
    assert sensor.extra_state_attributes["librus_average"] == 4.8
    if cls is LibrusSubjectAverageSensor:
        assert sensor.native_value == 4.5  # nasza srednia
    else:
        assert sensor.extra_state_attributes["average"] == 4.5


@pytest.mark.parametrize("cls", [LibrusSubjectGradesSensor, LibrusSubjectAverageSensor])
@pytest.mark.parametrize(
    "librus_averages",
    [None, {}, {"matematyka": {"1": None}}, {"inny": {"1": 3.0}}],
)
def test_librus_average_is_none_when_librus_does_not_say(cls, librus_averages):
    data = _data(librus_averages)
    if librus_averages is None:
        del data["librus_averages"]  # stary cache bez nowego klucza
    assert _sensor(cls, data).extra_state_attributes["librus_average"] is None


def test_librus_average_follows_current_semester_and_tolerates_int_keys():
    sensor = _sensor(LibrusSubjectAverageSensor, _data({"matematyka": {1: 3.0, 2: 4.0}}, semester=2))
    assert sensor.extra_state_attributes["librus_average"] == 4.0

