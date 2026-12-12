"""Parser wartosci oceny (`grade_values`) i srednie: skala 1-6 vs procenty.

Przypadki z audytu forka (procaktomasz #65, #52): `+5`, `0`, wyniki procentowe
i punktowe nie moga zawyzac ani zanizac sredniej z ocen 1-6.
"""

from __future__ import annotations

import pytest

from custom_components.librus_apix.grade_values import parse_grade_value
from custom_components.librus_apix.sensor import _grade_average, _grade_average_percent


@pytest.mark.parametrize(
    ("grade", "expected"),
    [
        ("5", (5.0, None)),
        ("4+", (4.5, None)),
        ("3-", (2.75, None)),
        ("+5", (5.5, None)),
        ("-5", (4.75, None)),
        ("4=", (4.0, None)),
        (" 6 ", (6.0, None)),
        ("0", (None, None)),
        ("7", (None, 7.0)),
        ("", (None, None)),
        ("np", (None, None)),
        ("T", (None, None)),
        ("+5+", (None, None)),
        ("68", (None, 68.0)),
        ("100", (None, 100.0)),
        ("95%", (None, 95.0)),
        ("45,5%", (None, 45.5)),
        ("85/100", (None, 85.0)),
        ("14/20", (None, 70.0)),
        ("1/0", (None, None)),
        ("4,5", (4.5, None)),
        ("4.25", (4.25, None)),
        ("6+", (6.0, None)),
        ("6,5", (6.0, None)),
        ("1-", (1.0, None)),
        ("4/5", (4.5, None)),
        ("5/6", (5.5, None)),
        ("1/2", (1.5, None)),
        ("3/5", (None, 60.0)),
        ("5/5", (None, 100.0)),
    ],
)
def test_parse_grade_value(grade, expected):
    assert parse_grade_value(grade) == expected


def test_point_grade_uses_computed_percent():
    point = {"type": "points", "percent": 70.0}
    assert parse_grade_value("14", point) == (None, 70.0)


@pytest.mark.parametrize("grade", ["5", "99", "100"])
def test_point_grade_without_percent_is_unknown(grade):
    # Surowych punktow bez znanej skali nie czytamy ani jak ocene, ani jak procent.
    assert parse_grade_value(grade, {"type": "points", "percent": None}) == (None, None)


@pytest.mark.parametrize(
    ("grade", "category", "expected"),
    [
        ("5", "kartkówka (0-10)", (None, 50.0)),
        ("14", "kartkówka (0-20)", (None, 70.0)),
        ("5,5", "sprawdzian (0-10)", (None, 55.0)),
        ("np", "kartkówka (0-10)", (None, None)),
        ("5", "kartkówka", (5.0, None)),
    ],
)
def test_category_point_range_decides_percent(grade, category, expected):
    assert parse_grade_value(grade, {"category": category}) == expected


def _g(grade, **extra):
    return {"grade": grade, **extra}


@pytest.mark.parametrize(
    ("grades", "expected"),
    [
        ([_g("+5")] * 3, 5.5),
        ([_g("5"), _g("5"), _g("+5"), _g("+5")], 5.25),
        ([_g("-5"), _g("5")], 4.88),
        ([_g("5"), _g("68")], 5.0),
        ([_g("6"), _g("0")], 6.0),
        ([_g("0"), _g("0")], None),
        ([_g("5+"), _g("4-")], 4.62),
        ([_g("5", weight=2), _g("3", weight=1)], 4.33),
    ],
)
def test_grade_average_scale_only(grades, expected):
    assert _grade_average(grades) == expected


def test_percent_average_separate_from_scale():
    grades = [_g("5"), _g("68"), _g("90%"), _g("14", type="points", percent=70.0)]
    assert _grade_average(grades) == 5.0
    assert _grade_average_percent(grades) == 76.0


def test_percent_average_pools_points_by_max():
    grades = [
        _g("100", type="points", percent=100.0, max_points=100),
        _g("14", type="points", percent=70.0, max_points=20),
    ]
    # (100 + 14) / (100 + 20), nie srednia z 100 i 70.
    assert _grade_average_percent(grades) == 95.0


def test_percent_average_pool_uses_weights_and_plain_percents_count_as_out_of_100():
    grades = [
        _g("14", type="points", percent=70.0, max_points=20, weight=2),
        _g("90%"),
    ]
    assert _grade_average_percent(grades) == round((28 + 90) / (40 + 100) * 100, 2)


def test_percent_average_none_without_percent_grades():
    assert _grade_average_percent([_g("5"), _g("4+")]) is None


def test_percent_average_respects_counts_and_correction():
    grades = [
        _g("60", counts=False),
        _g("80"),
        _g("40", corrected_by={"grade": "90"}),
        _g("90"),
    ]
    assert _grade_average_percent(grades) == 85.0


# ---------------------------------------------------------------------------
# Atrybut `average_percent` na sensorach
# ---------------------------------------------------------------------------

from unittest.mock import MagicMock  # noqa: E402

from custom_components.librus_apix.sensor import (  # noqa: E402
    LibrusSubjectAverageSensor,
    LibrusSubjectGradesSensor,
    _attrs_overall_average,
)


def _data():
    grades = [
        {"grade": "+5", "date": "2026-10-01", "is_recent": False},
        {"grade": "4", "date": "2026-10-02", "is_recent": False},
        {"grade": "14", "date": "2026-10-03", "is_recent": False, "type": "points",
         "percent": 70.0, "max_points": 20},
        {"grade": "90%", "date": "2026-10-04", "is_recent": False},
    ]
    return {"grades_by_subject": {"matematyka": grades}, "current_semester": 1}


def _coordinator():
    coordinator = MagicMock()
    coordinator.data = _data()
    return coordinator


def test_subject_grades_sensor_exposes_average_percent():
    sensor = LibrusSubjectGradesSensor(_coordinator(), "matematyka", MagicMock(entry_id="e"))
    attrs = sensor.extra_state_attributes
    assert attrs["average"] == 4.75
    assert attrs["average_percent"] == 86.67
    assert {d["grade"]: d.get("percent") for d in attrs["grade_details"]}["14"] == 70.0


def test_subject_average_sensor_state_is_scale_average_only():
    sensor = LibrusSubjectAverageSensor(_coordinator(), "matematyka", MagicMock(entry_id="e"))
    assert sensor.native_value == 4.75
    assert sensor.extra_state_attributes["average_percent"] == 86.67


def test_overall_average_attrs_expose_percent():
    attrs = _attrs_overall_average(_data())
    assert attrs["average_percent"] == 86.67
