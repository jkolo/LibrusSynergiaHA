from datetime import date

import pytest

from custom_components.librus_apix.time_utils import (
    days_until,
    schedule_months_ahead,
    today,
)


@pytest.mark.parametrize("day, months", [
    (date(2026, 12, 1), 2),   # +35 = 5 stycznia
    (date(2026, 12, 12), 2),  # +35 = 16 stycznia
    (date(2026, 1, 1), 2),    # +35 = 5 lutego
    (date(2026, 1, 28), 3),   # +35 = 4 marca: styczen, luty, marzec
    (date(2026, 3, 5), 2),    # +35 = 9 kwietnia
    (date(2026, 3, 27), 3),   # +35 = 1 maja
])
def test_schedule_months_cover_current_month_and_35_days(day, months):
    assert schedule_months_ahead(day) == months


def test_days_until_is_relative_to_given_day():
    assert days_until("2026-12-15", today_=date(2026, 12, 12)) == 3
    assert days_until("2026-12-12", today_=date(2026, 12, 12)) == 0
    assert days_until("2026-12-10", today_=date(2026, 12, 12)) == -2
    assert days_until(None) is None
    assert days_until("zle") is None


async def test_today_uses_ha_time_zone(hass, freezer):
    # 23:30 UTC 11 grudnia to juz 12 grudnia w Warszawie.
    await hass.config.async_set_time_zone("Europe/Warsaw")
    freezer.move_to("2026-12-11 23:30:00+00:00")
    assert today() == date(2026, 12, 12)
