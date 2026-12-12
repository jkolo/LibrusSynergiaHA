"""Tests for LibrusDataStore."""

from __future__ import annotations

from datetime import timezone
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from librus_apix.student_information import StudentInformation

from custom_components.librus_apix._data_store import LibrusDataStore


@pytest.fixture
def real_student_info() -> StudentInformation:
    return StudentInformation(
        name="Jan Kowalski",
        class_name="5A",
        number=12,
        tutor="Anna Nowak",
        school="SP 1",
        lucky_number=7,
    )


@pytest.fixture
def sample_data(real_student_info) -> dict:
    return {
        "student_info": real_student_info,
        "grades": [{"subject": "Matematyka", "grade": "5", "date": "2025-09-15",
                     "category": "Sprawdzian", "teacher": "Anna", "semester": 1, "type": "numeric"}],
        "messages": [{"href": "/msg/1", "title": "Zebranie", "author": "Dyrektor",
                       "date": "2025-09-10", "unread": True, "notification_dismissed": False}],
        "grades_by_subject": {"Matematyka": []},
        "upcoming_exams": [{"date": "2025-09-20", "subject": "Polski", "title": "Wypracowanie"}],
        "schedule": [],
        "timetable": [],
        "attendance": [],
        "attendance_frequency": {},
        "attendance_by_subject": {},
        "announcements": [{"date": "2025-09-01", "title": "Nowy rok"}],
        "current_semester": 1,
    }


async def test_load_returns_none_when_no_cache(hass: HomeAssistant) -> None:
    """async_load zwraca None gdy storage jest pusty."""
    store = LibrusDataStore(hass, "entry_abc")
    result = await store.async_load()
    assert result is None


async def test_save_and_load_roundtrip(hass: HomeAssistant, sample_data) -> None:
    """Zapis i odczyt roundtrip zachowuje wszystkie klucze danych."""
    store = LibrusDataStore(hass, "entry_abc")
    ts = dt_util.utcnow()

    await store.async_save(sample_data, ts)
    result = await store.async_load()

    assert result is not None
    data, saved_at = result.data, result.saved_at

    # Timestamp zwrócony zgodnie z zapisanym
    assert saved_at.replace(tzinfo=timezone.utc) == ts.replace(tzinfo=timezone.utc) or abs(
        (saved_at - ts).total_seconds()
    ) < 1

    # student_info deserializowany do StudentInformation
    si = data["student_info"]
    assert isinstance(si, StudentInformation)
    assert si.name == "Jan Kowalski"
    assert si.class_name == "5A"
    assert si.number == 12
    assert si.tutor == "Anna Nowak"
    assert si.lucky_number == 7

    # Inne klucze zachowane
    assert data["grades"] == sample_data["grades"]
    assert data["messages"] == sample_data["messages"]
    assert data["current_semester"] == 1
    assert data["upcoming_exams"] == sample_data["upcoming_exams"]
    assert data["announcements"] == sample_data["announcements"]


async def test_load_returns_none_on_corrupted_cache(hass: HomeAssistant) -> None:
    """async_load zwraca None gdy cache jest uszkodzony (brak _saved_at)."""
    store = LibrusDataStore(hass, "entry_xyz")
    # Zapisz bezpośrednio do wewnętrznego store z brakującym _saved_at
    await store._store.async_save({"data": {"current_semester": 1}})
    result = await store.async_load()
    assert result is None


async def test_student_info_none_survives_roundtrip(hass: HomeAssistant) -> None:
    """None w student_info nie psuje zapisu/odczytu."""
    store = LibrusDataStore(hass, "entry_abc")
    data = {"student_info": None, "grades": [], "current_semester": 2}
    ts = dt_util.utcnow()

    await store.async_save(data, ts)
    result = await store.async_load()

    assert result is not None
    loaded_data = result.data
    assert loaded_data["student_info"] is None
    assert loaded_data["current_semester"] == 2


async def test_lucky_number_string_preserved(hass: HomeAssistant) -> None:
    """lucky_number='?' (str) zachowuje typ po roundtrip."""
    store = LibrusDataStore(hass, "entry_abc")
    si = StudentInformation(
        name="Ewa", class_name="3B", number=5,
        tutor="Jan", school="SP2", lucky_number="?",
    )
    data = {"student_info": si, "grades": [], "current_semester": 1}
    await store.async_save(data, dt_util.utcnow())

    result = await store.async_load()
    assert result is not None
    loaded_si = result.data["student_info"]
    assert isinstance(loaded_si, StudentInformation)
    assert loaded_si.lucky_number == "?"


async def test_async_clear_removes_cache(hass: HomeAssistant, sample_data) -> None:
    """async_clear usuwa cache — kolejny load zwraca None."""
    store = LibrusDataStore(hass, "entry_abc")
    await store.async_save(sample_data, dt_util.utcnow())
    assert await store.async_load() is not None

    await store.async_clear()
    assert await store.async_load() is None


async def test_seeded_and_version_roundtrip(hass: HomeAssistant, sample_data) -> None:
    store = LibrusDataStore(hass, "entry_abc", "4.1.0")
    await store.async_save(sample_data, dt_util.utcnow(), seeded={"grades", "messages"})

    result = await store.async_load()

    assert result.seeded == frozenset({"grades", "messages"})
    assert result.version_changed is False


async def test_other_version_flags_version_changed(hass: HomeAssistant, sample_data) -> None:
    await LibrusDataStore(hass, "entry_abc", "4.0.0").async_save(
        sample_data, dt_util.utcnow(), seeded={"grades"}
    )

    result = await LibrusDataStore(hass, "entry_abc", "4.1.0").async_load()

    assert result.version_changed is True
    assert result.seeded == frozenset({"grades"})  # ten sam schemat — seeded zostaje
    assert result.data["grades"] == sample_data["grades"]


async def test_other_seen_schema_keeps_data_but_drops_seeded(
    hass: HomeAssistant, sample_data
) -> None:
    store = LibrusDataStore(hass, "entry_abc", "4.1.0")
    await store.async_save(sample_data, dt_util.utcnow(), seeded={"grades"})
    raw = await store._store.async_load()
    raw["_seen_schema"] = 0
    await store._store.async_save(raw)

    result = await store.async_load()

    assert result is not None
    assert result.data["grades"] == sample_data["grades"]
    assert result.seeded == frozenset()


async def test_cache_without_schema_marker_drops_seeded(hass: HomeAssistant) -> None:
    """Cache sprzed tej zmiany nie ma _seen_schema — dziedziny seedujemy od nowa."""
    store = LibrusDataStore(hass, "entry_abc", "4.1.0")
    await store._store.async_save({
        "_saved_at": dt_util.utcnow().isoformat(),
        "data": {"grades": [], "current_semester": 1},
    })

    result = await store.async_load()

    assert result.seeded == frozenset()
    assert result.version_changed is True


async def test_load_survives_storage_exception(hass: HomeAssistant) -> None:
    store = LibrusDataStore(hass, "entry_abc")
    with patch.object(store._store, "async_load", side_effect=ValueError("bad json")):
        assert await store.async_load() is None


async def test_absence_symbols_roundtrip_and_drop_on_other_schema(
    hass: HomeAssistant, sample_data
) -> None:
    store = LibrusDataStore(hass, "entry_abs", "4.1.0")
    await store.async_save(
        sample_data, dt_util.utcnow(), absence_symbols={"a/1": "nb"}
    )
    assert (await store.async_load()).absence_symbols == {"a/1": "nb"}
    raw = await store._store.async_load()
    raw["_seen_schema"] = 0
    await store._store.async_save(raw)
    assert (await store.async_load()).absence_symbols == {}
