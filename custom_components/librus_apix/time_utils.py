"""Czas "teraz" w strefie HA — jedno zrodlo dla koordynatora, klienta i sensorow.

`date.today()` bierze strefe systemu, a HA ma wlasna (`hass.config.time_zone`);
na hoscie w UTC dzien zmienialby sie o 1:00/2:00 zamiast o polnocy.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from homeassistant.util import dt as dt_util

# Terminarz sieganie co najmniej tylu dni w przod (pelne miesiace).
SCHEDULE_HORIZON_DAYS = 35


# Godziny z Librusa to czas scienny w Polsce, niezaleznie od strefy HA.
SCHOOL_TZ = ZoneInfo("Europe/Warsaw")


def school_datetime(day: date, at: time) -> datetime:
    """Data + godzina z Librusa (czas polski) jako datetime w strefie HA."""
    return datetime.combine(day, at, tzinfo=SCHOOL_TZ).astimezone(
        dt_util.DEFAULT_TIME_ZONE
    )


def today() -> date:
    """Dzisiejsza data w strefie czasowej HA."""
    return dt_util.now().date()


def days_until(iso: str | None, *, today_: date | None = None) -> int | None:
    """Dni od dzis do daty ISO (`YYYY-MM-DD`); None gdy brak/zla data."""
    if not iso:
        return None
    try:
        target = date.fromisoformat(iso[:10])
    except ValueError:
        return None
    return (target - (today_ or today())).days


def schedule_months_ahead(today_: date | None = None) -> int:
    """Liczba miesiecy od biezacego, ktore pokrywaja [1. dnia miesiaca, dzis + 35 dni]."""
    start = today_ or today()
    end = start + timedelta(days=SCHEDULE_HORIZON_DAYS)
    return (end.year * 12 + end.month) - (start.year * 12 + start.month) + 1


_RECENT_FORMATS = (
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
)


def is_recent(date_str: str | None) -> bool:
    """True, gdy `date_str` to dzis albo wczoraj (liczone przy odczycie, w strefie HA)."""
    if not date_str:
        return False
    yesterday = today() - timedelta(days=1)
    for fmt in _RECENT_FORMATS:
        try:
            return datetime.strptime(date_str.strip(), fmt).date() >= yesterday
        except ValueError:
            continue
    return False
