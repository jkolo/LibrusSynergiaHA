"""Czas "teraz" w strefie HA — jedno zrodlo dla koordynatora, klienta i sensorow.

`date.today()` bierze strefe systemu, a HA ma wlasna (`hass.config.time_zone`);
na hoscie w UTC dzien zmienialby sie o 1:00/2:00 zamiast o polnocy.
"""

from __future__ import annotations

from datetime import date, timedelta

from homeassistant.util import dt as dt_util

# Terminarz sieganie co najmniej tylu dni w przod (pelne miesiace).
SCHEDULE_HORIZON_DAYS = 35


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
