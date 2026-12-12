"""Unit tests for pure helper functions in the Librus APIX integration."""

from __future__ import annotations

from custom_components.librus_apix.time_utils import today as _today
from datetime import date, timedelta
from unittest.mock import patch

import pytest

from custom_components.librus_apix.coordinator import _is_recent, _add_lru, _MAX_SEEN_ITEMS
from custom_components.librus_apix.sensor import _grade_average


class TestGradeAverage:
    """_grade_average — averaging Polish-format grades."""

    def test_empty_returns_none(self):
        assert _grade_average([]) is None

    def test_only_invalid_returns_none(self):
        assert _grade_average([{"grade": "X"}, {"grade": ""}]) is None

    def test_single_grade(self):
        assert _grade_average([{"grade": "4"}]) == 4.0

    def test_plus_adds_half(self):
        assert _grade_average([{"grade": "4+"}]) == 4.5

    def test_minus_subtracts_quarter(self):
        assert _grade_average([{"grade": "4-"}]) == 3.75

    def test_average_of_mixed(self):
        # (5 + 3 + 4.5) / 3 = 4.166... → 4.17
        assert _grade_average([
            {"grade": "5"},
            {"grade": "3"},
            {"grade": "4+"},
        ]) == 4.17

    def test_invalid_skipped_not_failed(self):
        # 5 valid + 1 invalid → average from the valid one only
        assert _grade_average([
            {"grade": "5"},
            {"grade": "abc"},
        ]) == 5.0

    def test_corrected_grade_is_left_out(self):
        # A grade that was replaced by a correction no longer counts.
        replaced = {"grade": "1", "corrected_by": {"grade": "6", "date": "2026-09-28"}}
        assert _grade_average([replaced, {"grade": "6"}]) == 6.0

    def test_correction_itself_counts(self):
        correction = {"grade": "6", "correction_of": {"grade": "1", "date": "2026-09-17"}}
        assert _grade_average([correction, {"grade": "4"}]) == 5.0

    def test_grades_without_link_keys_are_unaffected(self):
        assert _grade_average([{"grade": "1", "corrected_by": None}, {"grade": "5"}]) == 3.0


    # --- Średnia ważona: tylko gdy Librus podaje wagę / "Licz do średniej" ---

    def test_unknown_counts_and_weight_give_plain_mean(self):
        # Szkoły bez średniej ważonej: counts/weight == None → zwykła średnia.
        assert _grade_average([
            {"grade": "5", "counts": None, "weight": None},
            {"grade": "2", "counts": None, "weight": None},
        ]) == 3.5

    def test_grade_not_counting_is_left_out(self):
        assert _grade_average([
            {"grade": "1", "counts": False, "weight": 2},
            {"grade": "5", "counts": True, "weight": 2},
        ]) == 5.0

    def test_weights_are_applied(self):
        # (5*3 + 2*1) / 4 = 4.25
        assert _grade_average([
            {"grade": "5", "counts": True, "weight": 3},
            {"grade": "2", "counts": True, "weight": 1},
        ]) == 4.25

    def test_missing_weight_counts_as_one(self):
        # (5*3 + 3*1) / 4 = 4.5
        assert _grade_average([
            {"grade": "5", "weight": 3},
            {"grade": "3", "weight": None},
        ]) == 4.5

    def test_zero_weight_is_left_out(self):
        assert _grade_average([
            {"grade": "1", "weight": 0},
            {"grade": "5", "weight": 2},
        ]) == 5.0

class TestIsRecent:
    """_is_recent — date freshness within last 24h window."""

    def test_empty_string_false(self):
        assert _is_recent("") is False

    def test_unparseable_false(self):
        assert _is_recent("not a date") is False

    def test_today_polish_format(self):
        today = _today().strftime("%d.%m.%Y")
        assert _is_recent(today) is True

    def test_yesterday_polish_format(self):
        yesterday = (_today() - timedelta(days=1)).strftime("%d.%m.%Y")
        assert _is_recent(yesterday) is True

    def test_two_days_ago_false(self):
        old = (_today() - timedelta(days=2)).strftime("%d.%m.%Y")
        assert _is_recent(old) is False

    def test_iso_format(self):
        today = _today().strftime("%Y-%m-%d")
        assert _is_recent(today) is True

    def test_with_time(self):
        today = _today().strftime("%d.%m.%Y 12:30")
        assert _is_recent(today) is True


class TestAddLru:
    """_add_lru — bounded OrderedDict-as-LRU helper."""

    def test_inserts_under_cap(self):
        from collections import OrderedDict
        d: OrderedDict[int, None] = OrderedDict()
        _add_lru(d, 1)
        _add_lru(d, 2)
        assert list(d.keys()) == [1, 2]

    def test_re_add_moves_to_end(self):
        from collections import OrderedDict
        d: OrderedDict[int, None] = OrderedDict()
        _add_lru(d, 1)
        _add_lru(d, 2)
        _add_lru(d, 1)  # touched, becomes most-recent
        assert list(d.keys()) == [2, 1]

    def test_evicts_oldest_over_cap(self):
        from collections import OrderedDict
        d: OrderedDict[int, None] = OrderedDict()
        # Fill exactly to cap.
        for i in range(_MAX_SEEN_ITEMS):
            _add_lru(d, i)
        assert len(d) == _MAX_SEEN_ITEMS
        # One more — oldest (0) must be evicted.
        _add_lru(d, _MAX_SEEN_ITEMS)
        assert len(d) == _MAX_SEEN_ITEMS
        assert 0 not in d
        assert _MAX_SEEN_ITEMS in d
