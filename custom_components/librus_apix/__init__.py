"""The Librus APIX integration."""

from __future__ import annotations

import asyncio
import email.header
import email.message
import hashlib
import html as html_lib
import logging
import os
import random
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date as _date, datetime as _dt, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypeVar
from urllib.parse import urljoin, urlsplit

import uuid

import voluptuous as vol
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util
from librus_apix import urls as librus_urls
from librus_apix.announcements import get_announcements
from librus_apix.attendance import get_attendance
from librus_apix.client import Client, Token, new_client
from librus_apix.exceptions import (
    AuthorizationError,
    MaintananceError,
    ParseError,
    TokenError,
    TokenKeyError,
)
from librus_apix.grades import get_grades
from librus_apix.homework import get_homework
from librus_apix.messages import get_max_page_number, get_received
from librus_apix.schedule import get_schedule
from librus_apix.student_information import get_student_information
from librus_apix.timetable import get_timetable
import requests
from urllib3.util import parse_url as urllib3_parse_url
from requests.cookies import RequestsCookieJar

from ._data_store import LibrusDataStore
from ._message_store import ReadMessagesStore
from .homework_merge import GATEWAY_BLOCKED, _GatewayBlocked, normalize_homework_id
from .const import (
    DEFAULT_BASE_MINUTES,
    DEFAULT_HUMANIZE,
    DOMAIN,
    OPT_BASE_MINUTES,
    OPT_HUMANIZE,
    SERVICE_CLEAR_DISMISSED_NOTIFICATIONS,
    SERVICE_DISMISS_MESSAGE_NOTIFICATION,
    SERVICE_DOWNLOAD_ATTACHMENT,
    SERVICE_FETCH_MESSAGE_CONTENT,
    SERVICE_LIST_MESSAGES,
    SERVICE_RESTORE_MESSAGE_NOTIFICATION,
)
from .coordinator import LibrusDataUpdateCoordinator
from .grade_values import POINT_RANGE_RE, parse_grade_value
from .humanize import build_headers, pick_user_agent
from .schedule_parser import clean_details, parse_month, substitution_subject
from .schedule_types import EXAM_TYPES, classify_event, is_day_off_type
from .time_utils import is_recent as _is_recent, today as _today
from .timetable_parser import parse_week, week_param

T = TypeVar("T")

_LOGGER = logging.getLogger(__name__)

# Blokada ponownego logowania po chwilowym bledzie logowania (s).
_TRANSIENT_LOGIN_BLOCK = 120

# (connect, read) w sekundach dla kazdego zapytania do Librusa.
_REQUEST_TIMEOUT = (10, 30)

_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_PL_DATE_RE = re.compile(r"\d{2}\.\d{2}\.\d{4}")


def _parse_librus_date(text: str) -> _date | None:
    """Wyciagnij date z tekstu Librusa ("2026-10-02 piątek", "02.10.2026")."""
    if m := _ISO_DATE_RE.search(text or ""):
        try:
            return _date.fromisoformat(m.group())
        except ValueError:
            return None
    if m := _PL_DATE_RE.search(text or ""):
        try:
            return _dt.strptime(m.group(), "%d.%m.%Y").date()
        except ValueError:
            return None
    return None


def _fetch_schedule_month(
    client: Client, month: str, year: str
) -> tuple[dict[int, list[Any]], bool]:
    """Terminarz miesiaca: wlasny parser, a przy jego bledzie parsowania biblioteka.

    Zasady jak w `_fetch_timetable_week`. Zwraca `(dzien -> wpisy, fallback_used)`.
    """
    response = client.post(client.SCHEDULE_URL, data={"rok": year, "miesiac": month})
    try:
        return parse_month(response.text), False
    except (ParseError, ValueError) as err:
        _LOGGER.warning(
            "Schedule parser failed for %s/%s (%s) — using librus-apix",
            month, year, err,
        )
    # Ta sama odpowiedz trafia do biblioteki — bez drugiego zapytania do Librusa.
    replay = SimpleNamespace(
        SCHEDULE_URL=client.SCHEDULE_URL, post=lambda *_a, **_k: response
    )
    return get_schedule(replay, month, year, False), True


def _fetch_timetable_week(
    client: Client, monday: _dt
) -> tuple[list[list[Any]], bool]:
    """Plan tygodnia: wlasny parser, a przy jego bledzie parsowania biblioteka.

    Zapytanie jest poza `try`: bledy sieci (czesto podklasy `ValueError`) i
    `TokenError` ida normalna sciezka. Zwraca `(tydzien, fallback_used)`;
    wynik z biblioteki ma gorsza jakosc (sklejone przesuniecia), wiec cykl z
    `fallback_used` nie wysyla zdarzen o planie.
    """
    response = client.post(
        client.TIMETABLE_URL, data={"tydzien": week_param(monday)}
    )
    try:
        return parse_week(response.text), False
    except (ParseError, ValueError) as err:
        _LOGGER.warning(
            "Timetable parser failed for week of %s (%s) — using librus-apix",
            monday.date(), err,
        )
    # Ta sama odpowiedz trafia do biblioteki — bez drugiego zapytania do Librusa.
    replay = SimpleNamespace(
        TIMETABLE_URL=client.TIMETABLE_URL, post=lambda *_a, **_k: response
    )
    return get_timetable(replay, monday), True


# Polskie nazwy dni tygodnia (date.weekday(): 0 = poniedzialek) — stala
# zamiast strftime("%A"), ktore zalezy od locale kontenera HA.
_WEEKDAYS_PL = (
    "poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela",
)

PLATFORMS = ["sensor", "calendar", "event"]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Karty Lovelace dostarczane z integracja (plik w www/ -> URL).
_CARD_FILES = (
    "librus-messages-card.js",
    "librus-grades-card.js",
    "librus-subject-grades-card.js",
    "librus-schedule-card.js",
)
_CARD_URL_PREFIX = "/librus_apix/"


def _card_versions(www_dir: Path) -> dict[str, str]:
    """Wersja (?v=) kazdej karty z hasha tresci pliku; usuwa stare *.js.gz.

    Wersja z manifestu nie zmieniala sie przy przebudowie JS, wiec
    przegladarki trzymaly stara karte pod tym samym URL. aiohttp podaje
    klientom z gzip sasiedni .gz — .gz starszy od .js (albo bez .js)
    zaslanialby nowa karte, wiec go usuwamy. Wolac w executorze (I/O).
    """
    if not www_dir.is_dir():
        return {}
    for gz in www_dir.glob("*.js.gz"):
        source = gz.with_suffix("")
        try:
            if not source.exists() or gz.stat().st_mtime < source.stat().st_mtime:
                gz.unlink()
                _LOGGER.info("Removed stale %s", gz.name)
        except OSError as err:
            _LOGGER.warning("Could not remove stale %s: %s", gz.name, err)
    versions: dict[str, str] = {}
    for js in www_dir.glob("*.js"):
        try:
            versions[js.name] = hashlib.sha256(js.read_bytes()).hexdigest()[:10]
        except OSError:
            continue
    return versions


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Zarejestruj karty Lovelace jako statyczne zasoby HA."""
    www_dir = Path(__file__).parent / "www"
    if hass.http is None:
        return True
    versions = await hass.async_add_executor_job(_card_versions, www_dir)
    static_paths: list[StaticPathConfig] = []
    for name in _CARD_FILES:
        js = www_dir / name
        if not js.exists():
            continue
        path = f"{_CARD_URL_PREFIX}{name}"
        static_paths.append(StaticPathConfig(path, str(js), cache_headers=False))
        url = f"{path}?v={versions[name]}" if name in versions else path
        hass.async_create_task(_async_ensure_lovelace_resource(hass, url))
    if static_paths:
        await hass.http.async_register_static_paths(static_paths)
        _LOGGER.debug("Librus Lovelace cards registered: %s", [p.url_path for p in static_paths])
    return True


# Karty rejestrowane sa rownolegle (async_create_task per karta); kazde
# wywolanie robi load -> save na tym samym pliku lovelace_resources, wiec
# bez blokady zapisy nadpisuja sie nawzajem.
_LOVELACE_RESOURCES_LOCK = asyncio.Lock()


async def _async_ensure_lovelace_resource(hass: HomeAssistant, url: str) -> None:
    """Serializuje _async_ensure_lovelace_resource_locked."""
    async with _LOVELACE_RESOURCES_LOCK:
        await _async_ensure_lovelace_resource_locked(hass, url)


async def _async_ensure_lovelace_resource_locked(hass: HomeAssistant, url: str) -> None:
    """Dodaj lub zaktualizuj wpis karty Lovelace — dokladnie jeden na sciezke.

    Dopasowuje po sciezce (bez query string). Pierwszy pasujacy wpis dostaje
    aktualny URL (?v=<wersja> wymusza reload JS), pozostale sa usuwane.
    Duplikaty powodowaly, ze przegladarka ladowala kilka wersji karty,
    customElements.define() rzucal wyjatek, a wygrywala przypadkowa
    (czesto stara) wersja.
    """
    from homeassistant.helpers.storage import Store

    base_path = url.split("?")[0]

    def _matches(item: dict) -> bool:
        return item.get("url", "").split("?")[0] == base_path

    store = Store(hass, 1, "lovelace_resources", minor_version=1)
    data = await store.async_load() or {"items": []}
    items: list[dict] = data.setdefault("items", [])

    matching = [item for item in items if _matches(item)]
    changed = False
    if not matching:
        items.append({"id": uuid.uuid4().hex, "url": url, "type": "module"})
        _LOGGER.info("Registered Lovelace resource: %s (effective after browser reload)", url)
        changed = True
    else:
        keep = matching[0]
        if keep.get("url") != url:
            keep["url"] = url  # Zaktualizuj wersje (cache bust)
            _LOGGER.info("Updated Lovelace resource to %s", url)
            changed = True
        if len(matching) > 1:
            data["items"] = [i for i in items if i is keep or not _matches(i)]
            _LOGGER.info(
                "Removed %d duplicate Lovelace resource(s) for %s",
                len(matching) - 1, base_path,
            )
            changed = True

    if changed:
        await store.async_save(data)

    # Powiadom na zywo aktywna kolekcje zasobow (dziala gdy lovelace juz skonfigurowane)
    # hass.data["lovelace"] to LovelaceData (obiekt, nie dict) — uzywamy getattr
    _lovelace_data = hass.data.get("lovelace")
    lovelace_resources = getattr(_lovelace_data, "resources", None) if _lovelace_data is not None else None
    # Niewczytana kolekcja (start HA) zwraca [] z async_items(), a
    # async_create_item() najpierw wczytuje plik — z wpisem zapisanym wyzej —
    # i dokladal duplikat. Po wczytaniu kolekcja i tak przeczyta nasz plik.
    if lovelace_resources is not None and getattr(lovelace_resources, "loaded", True):
        try:
            live_matching = [i for i in lovelace_resources.async_items() if _matches(i)]
            if not live_matching:
                await lovelace_resources.async_create_item({"res_type": "module", "url": url})
            else:
                # Zostaw wpis z aktualnym URL, jesli jest; inaczej zaktualizuj pierwszy.
                keep = next((i for i in live_matching if i.get("url") == url), live_matching[0])
                if keep.get("url") != url:
                    await lovelace_resources.async_update_item(
                        keep["id"], {"res_type": "module", "url": url}
                    )
                for dup in live_matching:
                    if dup is not keep:
                        await lovelace_resources.async_delete_item(dup["id"])
            _LOGGER.debug("Lovelace resource live-updated: %s", url)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Could not update Lovelace resource live: %s", exc)


@dataclass
class LibrusRuntimeData:
    """Runtime data stored on the config entry.

    Replaces the legacy hass.data[DOMAIN][entry_id] storage. HA cleans this
    up automatically when the entry is unloaded, so async_unload_entry just
    needs to forward the platform unload.
    """

    client: LibrusApiClient
    coordinator: LibrusDataUpdateCoordinator


type LibrusConfigEntry = ConfigEntry[LibrusRuntimeData]


class LibrusAuthError(Exception):
    """Raised when authentication permanently fails (likely password changed).

    Distinguished from a transient maintenance failure: emitted only after
    we've re-authenticated unsuccessfully twice in a row for the same fetch.
    Coordinator catches this and converts it to ConfigEntryAuthFailed so HA
    starts the reauth flow.
    """


class LibrusMaintenanceError(Exception):
    """Raised when Librus is in scheduled maintenance (HTTP 503).

    Raised instead of returning False from async_authenticate() so callers
    can distinguish maintenance from bad credentials without a flag.
    """


class LibrusTransientError(Exception):
    """Chwilowy problem z logowaniem (siec, zly format odpowiedzi, backoff).

    Nie liczy sie jako odrzucenie hasla: `_with_retry` zwraca wtedy None
    i koordynator zostaje przy danych z cache.
    """


# Klucze linii w opisie oceny (tooltip Librusa). Dluzsze przed krotszymi
# ("Obszar oceniania" przed "Obszar").
_DESC_KEYS = (
    "Ocena", "Przedmiot", "Obszar oceniania", "Obszar", "Umiejętność", "Treść oceny",
    "Data", "Nauczyciel", "Dodał", "Kategoria", "Poprawa oceny", "Komentarz",
    "Licz do średniej", "Waga",
)
# Klucze, ktore zawsze zaczynaja linie tooltipu — rozpoznajemy je takze po
# spacji ("Dodał: Nowak Anna Komentarz: abc" po sklejeniu `<br/>`).
_LINE_START_KEYS = ("Komentarz", "Poprawa oceny", "Licz do średniej", "Waga", "Dodał")
# Pozostale klucze po spacji to zwykly tekst ("odpowiedz Data: wczoraj");
# po innym znaku — linia sklejona przez librus-apix (`<br/>` usuwane bez
# separatora: "Licz do średniej: takWaga: 2").
_DESC_KEY_RE = re.compile(
    r"(?:(?<![ \t])("
    + "|".join(re.escape(k) for k in sorted(_DESC_KEYS, key=len, reverse=True))
    + r")|("
    + "|".join(re.escape(k) for k in sorted(_LINE_START_KEYS, key=len, reverse=True))
    + r")):[ \t]*"
)


def _split_desc(desc: str) -> list[tuple[str, str]]:
    """Pary (klucz, wartosc) z opisu oceny, w kolejnosci wystapienia.

    Wartosc trwa do nastepnego znanego klucza (takze sklejonego), wiec
    wieloliniowy komentarz zachowuje kontynuacje, a "Poprawa oceny" po
    "Komentarz" nie ginie.
    """
    matches = list(_DESC_KEY_RE.finditer(desc))
    pairs: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(desc)
        pairs.append((match.group(1) or match.group(2), desc[match.end():end].strip()))
    return pairs


def _parse_descriptive_desc(desc: str) -> dict[str, str]:
    """Opis oceny jako slownik klucz -> wartosc (przy powtorzeniu wygrywa ostatni)."""
    return dict(_split_desc(desc))


def _join_lines(text: str) -> str:
    return " · ".join(line.strip() for line in text.split("\n") if line.strip())


def _grade_description_text(desc: str) -> str:
    """Slowny opis oceny: "Treść oceny" (nowy schemat) albo druga linia "Ocena:".

    librus-apix zaczyna desc od "Ocena: <symbol>"; przy ocenach T/np Librus
    dodaje w tooltipie druga linie "Ocena: <opis>" (czasem wieloliniowa).
    """
    pairs = _split_desc(desc or "")
    for key, value in pairs:
        if key == "Treść oceny" and value:
            return _join_lines(value)
    ocena = [value for key, value in pairs if key == "Ocena"]
    return _join_lines(ocena[1]) if len(ocena) > 1 else ""


_COUNTS_RE = re.compile(r"Licz do średniej:\s*(tak|nie)", re.IGNORECASE)
_WEIGHT_RE = re.compile(r"Waga:\s*(\d+)")


def _tooltip_counts_and_weight(desc: str) -> tuple[bool | None, int | None]:
    """Read "Licz do średniej" and "Waga" from a grade tooltip.

    librus-apix defaults both to False / 0 when the lines are missing, but
    schools without weighted averages never show them — so a missing line
    means "Librus does not say" (None), not "does not count". The regexes
    tolerate lines glued by librus-apix ("Licz do średniej: takWaga: 2").
    """
    counts_match = _COUNTS_RE.search(desc)
    counts = counts_match.group(1).lower() == "tak" if counts_match else None
    weight_match = _WEIGHT_RE.search(desc)
    weight = int(weight_match.group(1)) if weight_match else None
    return counts, weight


def _librus_averages(avg_grades: Any) -> dict[str, dict[str, float | None]]:
    """Srednie przedmiotow z kolumn srednich Librusa: `{przedmiot: {"1"|"2"|"0": srednia}}`.

    `avg_grades` to slownik przedmiot -> lista `Gpa` z `get_grades` (okres 1,
    2 i 0 = roczna). Klucze okresow sa tekstowe, zeby ksztalt danych byl ten
    sam przed i po zapisie do cache (JSON). Gdy szkola nie pokazuje srednich,
    Librus ma tam "-" albo 0,00 — wtedy `None` (czujniki licza srednia same).
    """
    result: dict[str, dict[str, float | None]] = {}
    for subject, entries in (avg_grades or {}).items():
        periods: dict[str, float | None] = {}
        for gpa in entries or []:
            try:
                value = float(str(getattr(gpa, "gpa", "")).replace(",", ".").strip())
            except (TypeError, ValueError):
                value = None
            if value is not None and not 1.0 <= value <= 6.0:
                value = None
            periods[str(getattr(gpa, "semester", ""))] = (
                round(value, 2) if value is not None else None
            )
        result[_norm_subject(subject)] = periods
    return result


_POINT_MAX_RE = POINT_RANGE_RE
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)


def _norm_subject(subject: str) -> str:
    return " ".join(str(subject or "").split()).lower()


def _parse_point_grades(html: str) -> list[dict[str, Any]]:
    """Oceny z sekcji "Oceny punktowe" strony ocen.

    `librus_apix.grades.get_grades` pomija te wiersze (maja mniej kolumn niz
    tabela zwyklych ocen). Wiersz przedmiotu rozpoznajemy po obrazku z id
    `przedmioty_OP_<id>`; komorki (bez ikony): przedmiot, oceny I okresu,
    wynik I, oceny II okresu, wynik II, wynik roczny. Opis oceny jest w
    atrybucie `title` odnosnika, np. "Kategoria: Aktywnosc (0-100)<br>Data:
    2026-09-21 (pon.)<br>...". Kategoria ma w nawiasie zakres punktow — z
    niego liczymy `max_points` i `percent`.
    """
    from bs4 import BeautifulSoup

    if not html:
        return []
    soup = BeautifulSoup(html, "lxml")
    result: list[dict[str, Any]] = []
    for img in soup.select('img[id^="przedmioty_OP_"]'):
        row = img.find_parent("tr")
        if row is None or row.get("id"):
            continue  # wiersz szczegolow (ukryty) ma id
        cells = [
            td for td in row.find_all("td", recursive=False)
            if "screen-only" not in (td.get("class") or [])
        ]
        if len(cells) < 2:
            continue
        subject = _norm_subject(cells[0].get_text(" ", strip=True))
        for semester, index in ((1, 1), (2, 3)):
            if index >= len(cells):
                continue
            for link in cells[index].select("span.grade-box > a"):
                attrs: dict[str, str] = {}
                last_key = ""
                for part in _BR_RE.split(html_lib.unescape(link.get("title", ""))):
                    if ": " in part:
                        last_key, value = part.split(": ", 1)
                        last_key = last_key.strip()
                        attrs[last_key] = value.strip()
                    elif last_key and part.strip():
                        # Kontynuacja wieloliniowej wartosci (np. komentarza).
                        attrs[last_key] += "\n" + part.strip()
                category = attrs.get("Kategoria", "")
                max_points = None
                if match := _POINT_MAX_RE.search(category):
                    max_points = int(match.group(1))
                    category = category[: match.start()].strip()
                value = link.get_text(strip=True)
                percent = None
                if max_points:
                    try:
                        percent = round(float(value.replace(",", ".")) * 100 / max_points, 1)
                    except ValueError:
                        pass
                counts = {"TAK": True, "NIE": False}.get(
                    attrs.get("Licz do wyniku", "").strip().upper()
                )
                result.append({
                    "subject": subject,
                    "grade": value,
                    "value": None,
                    "percent": percent,
                    "max_points": max_points,
                    # Tri-state jak przy zwyklych ocenach: brak informacji = None.
                    "counts": counts,
                    "weight": None,
                    "date": attrs.get("Data", "")[:10],
                    "category": category,
                    "description": "",
                    "description_text": "",
                    "title": "",
                    "comment": attrs.get("Komentarz", ""),
                    "teacher": attrs.get("Nauczyciel", ""),
                    "semester": semester,
                    "type": "points",
                })
    return result


def _grade_identity(grade: dict[str, Any]) -> tuple[str, str, str]:
    """(przedmiot, data ISO, ocena) — ta sama ocena z dwoch zrodel."""
    return (
        _norm_subject(grade.get("subject", "")),
        str(grade.get("date") or "")[:10],
        str(grade.get("grade") or "").strip(),
    )


def _normalise_category(category: str) -> str:
    return " ".join(str(category or "").split()).casefold()


def _same_grade_in_both_sources(library: dict[str, Any], point: dict[str, Any]) -> bool:
    """Czy wpis z biblioteki to ta sama ocena co punktowa (a nie zwykla "5" z tego samego dnia).

    Tak, gdy kategoria z biblioteki niesie zakres punktow ("kartkowka (0-20)")
    albo po jego usunieciu jest ta sama kategoria co przy ocenie punktowej.
    """
    category = str(library.get("category") or "")
    if POINT_RANGE_RE.search(category):
        return True
    return _normalise_category(POINT_RANGE_RE.sub("", category)) == _normalise_category(
        point.get("category", "")
    )


def _merge_point_grades(
    library_grades: list[dict[str, Any]],
    point_grades: list[dict[str, Any]],
    semester: int,
) -> list[dict[str, Any]]:
    """Dolacz oceny punktowe z biezacego semestru do ocen z biblioteki.

    Biblioteka bywa zwraca te same oceny z kategoria "kartkowka (0-100)"
    (porty forka #49) — wtedy wygrywa wersja punktowa (skala, procent), a
    wpis z biblioteki jest zastepowany, po jednym na kazda ocene punktowa.
    Zastepujemy tylko wpis tej samej kategorii (patrz
    `_same_grade_in_both_sources`); zwykla ocena o takim samym tekscie i
    dacie, ale z inna kategoria, zostaje. Powtorzenia z biblioteki zostaja.
    """
    merged = list(library_grades)
    positions: dict[tuple[str, str, str], list[int]] = {}
    for index, grade in enumerate(merged):
        positions.setdefault(_grade_identity(grade), []).append(index)
    for point in point_grades:
        if point.get("semester") != semester:
            continue
        candidates = positions.get(_grade_identity(point), [])
        target = next(
            (i for i in candidates if _same_grade_in_both_sources(merged[i], point)), None
        )
        if target is None:
            merged.append(point)
        else:
            candidates.remove(target)
            merged[target] = point
    return merged


def _grades_semester(
    numeric: Any, descriptive: Any, averages: dict[str, dict[str, float | None]],
    point_grades: list[dict[str, Any]], fallback: int,
) -> int:
    """Biezacy semestr: dane Librusa przed regula miesiecy.

    Jesli w biezacym roku szkolnym sa juz oceny semestru 2 (albo niepusta
    srednia semestru 2), to semestr 2, nawet w styczniu; inaczej `fallback`
    (regula miesiecy: wrzesien-styczen = 1).
    """
    for groups in (numeric, descriptive):
        for by_subject in groups:
            for entries in by_subject.values():
                if any(getattr(entry, "semester", None) == 2 for entry in entries):
                    return 2
    if any(point.get("semester") == 2 for point in point_grades):
        return 2
    if any(periods.get("2") is not None for periods in averages.values()):
        return 2
    return fallback


def _behavior_points(text: str) -> int | float | None:
    """'-20' → -20, '1,5' → 1.5, inny tekst → None."""
    text = text.strip().replace(",", ".")
    try:
        return float(text) if "." in text else int(text)
    except ValueError:
        return None


def _behavior_cell_value(td: Any) -> str:
    val = td.get_text(strip=True)
    return "" if val == "-" else val


def _parse_behavior_entries(td: Any, semester: int) -> list[dict[str, Any]]:
    """Wpisy punktowe z komorki okresu (span.grade-box > a, tooltip w title)."""
    entries = []
    for a in td.select("span.grade-box > a"):
        value = a.get_text(strip=True)
        box = a.find_parent("span", class_="grade-box")
        negative = "negative-behaviour" in (box.get("class") or []) or value.startswith("-")
        # Tooltip: "Kategoria(-20)<br/>Zakres od: …<br />Data wystawienia: …"
        lines = [p.strip() for p in re.split(r"<br\s*/?>", a.get("title", ""))]
        fields = dict(
            line.split(":", 1) for line in lines[1:] if ":" in line
        )
        entries.append({
            "date": fields.get("Data wystawienia", "").strip(),
            "category": re.sub(r"\([-+]?\d+(?:[.,]\d+)?\)$", "", lines[0]).strip(),
            "points": _behavior_points(value),
            "kind": "negative" if negative else "positive",
            "teacher": fields.get("Dodał", "").strip(),
            "comment": fields.get("Komentarz", "").strip(),
            "semester": semester,
        })
    return entries


def _parse_behavior(html: str) -> dict[str, Any] | None:
    """Zachowanie ze strony ocen; None gdy szkola go nie pokazuje.

    librus-apix nie parsuje wiersza "Zachowanie". Wiersz glowny
    (`#przedmioty_zachowanie_node`) ma komorki: nazwa, okres 1 (wpisy
    punktowe), srodroczna, okres 2, roczna; podtabela `#przedmioty_zachowanie`
    ma punkty startowe, sumy i oceny przewidywane. Struktura wg forka
    procaktomasz/LibrusSynergiaHA (sprawdzona na prawdziwych kontach).
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    node = soup.select_one("#przedmioty_zachowanie_node")
    main_row = node.find_parent("tr") if node else None
    sub_table = soup.select_one("#przedmioty_zachowanie")
    if main_row is None and sub_table is None:
        return None

    result: dict[str, Any] = {
        "system": "grades",
        "points_start": None,
        "points_sem1": None,
        "points_sem2": None,
        "predicted_sem1": "",
        "predicted_year": "",
        "grade_sem1": "",
        "grade_year": "",
        "entries": [],
    }

    if sub_table is not None:
        semester = 1
        for tr in sub_table.find_all("tr"):
            text = tr.get_text(" ", strip=True)
            if "Okres 1" in text:
                semester = 1
                continue
            if "Okres 2" in text:
                semester = 2
                continue
            number = next(
                (p for td in tr.find_all("td")
                 if (p := _behavior_points(td.get_text(strip=True))) is not None),
                None,
            )
            if "Punkty startowe" in text:
                result["points_start"] = number
            elif "Suma" in text:
                result[f"points_sem{semester}"] = number
            elif "przewidywana" in text and ":" in text:
                value = text.split(":", 1)[1].strip()
                if value and value != "-":
                    key = "predicted_sem1" if "śródroczna" in text else "predicted_year"
                    result[key] = value

    if main_row is not None:
        cells = [
            td for td in main_row.find_all("td", recursive=False)
            if "screen-only" not in (td.get("class") or [])
        ]
        if len(cells) > 2:
            result["grade_sem1"] = _behavior_cell_value(cells[2])
        if len(cells) > 4:
            result["grade_year"] = _behavior_cell_value(cells[4])
        for semester, idx in ((1, 1), (2, 3)):
            if idx >= len(cells):
                continue
            td = cells[idx]
            if result["points_start"] is None:
                start = td.select_one('span[title*="Punkty startowe"]')
                if start is not None:
                    result["points_start"] = _behavior_points(start.get_text(strip=True))
            result["entries"].extend(_parse_behavior_entries(td, semester))

    result["entries"].sort(key=lambda e: e["date"], reverse=True)
    if result["points_start"] is not None or result["entries"]:
        result["system"] = "points"
    return result


_COMPLETED_PAGE_SIZE = 15
_COMPLETED_MAX_PAGES = 6
# "Kowalska Anna [Nowak Maria]" — zastepca w nawiasie kwadratowym.
_SUBSTITUTE_RE = re.compile(r"^(.*?)\s*\[(.+)\]\s*$")


def _parse_completed_lessons(html: str) -> list[dict[str, Any]]:
    """Wiersze strony "Zrealizowane lekcje".

    Wlasny parser zamiast `librus_apix.completed_lessons`: biblioteka zaklada
    stala liczbe kolumn (czesc szkol ma dodatkowa "e-Tablica") i rzuca
    ParseError na cala strone przy jednym nietypowym wierszu. Komorki bez
    klasy: nr lekcji, "przedmiot , nauczyciel", temat, … — frekwencje mamy
    z gateway API, wiec jej nie czytamy.

    Raises:
        TokenError: strona "Brak dostępu" (wygasla sesja) — jak w bibliotece,
            zeby `_with_retry` zalogowal sie ponownie zamiast zwrocic [].
    """
    from bs4 import BeautifulSoup
    from librus_apix.helpers import no_access_check

    lessons = []
    soup = no_access_check(BeautifulSoup(html, "lxml"))
    for tr in soup.select('table[class="decorated"] > tbody > tr'):
        cells = [
            td.get_text(" ", strip=True)
            for td in tr.find_all("td", attrs={"class": None})
        ]
        day_td = tr.select_one("td.center.small")
        day = _parse_librus_date(day_td.get_text(strip=True) if day_td else "")
        if len(cells) < 3 or day is None:
            continue
        subject, _, teacher = (p.strip() for p in cells[1].partition(","))
        substitute = ""
        if m := _SUBSTITUTE_RE.match(teacher):
            teacher, substitute = m.group(1).strip(), m.group(2).strip()
        lessons.append({
            "date": day.isoformat(),
            "lesson_number": int(cells[0]) if cells[0].isdigit() else None,
            "subject": subject,
            "teacher": teacher,
            "substitute": substitute,
            "topic": cells[2],
        })
    return lessons


_GATEWAY_NOTES = f"{librus_urls.GATEWAY_API_URL}/2.0/Notes"
_GATEWAY_NOTE_CATEGORIES = f"{librus_urls.GATEWAY_API_URL}/2.0/Notes/Categories"
_GATEWAY_V2 = f"{librus_urls.GATEWAY_API_URL}/2.0"
_GATEWAY_HOMEWORK = f"{_GATEWAY_V2}/HomeWorkAssignments"
# Slowniki zadan od nauczycieli trzymane w kliencie `_HOMEWORK_DICT_TTL` sekund
# (jedno pobranie na dobe).
_HOMEWORK_DICT_TTL = 24 * 3600
# Odswiezenie slownika po braku Id i ponowienie po nieudanym pobraniu: najwyzej co 6 h.
_HOMEWORK_DICT_RETRY = 6 * 3600
_HOMEWORK_ACCESS_CODES = ("access", "unauthorized", "forbidden", "deny")

# Pole `Positive` w uwagach gateway API (wg forka procaktomasz/LibrusSynergiaHA,
# sprawdzone na prawdziwych kontach).
_NOTE_KINDS = {0: "negative", 1: "positive", 2: "neutral"}


def _refresh_oauth(client: Client) -> None:
    """`refresh_oauth()` z odrzuceniem jako TokenError (-> logika `_with_retry`)."""
    try:
        client.refresh_oauth()  # cookie oauth_token wymagane przez gateway API
    except AuthorizationError as err:
        # librus-apix zglasza to samo dla kazdego kodu != 200. Tylko 401/403 to
        # brak dostepu; 5xx/429 to awaria — zwykly wyjatek (None, bez blokady).
        status = getattr(getattr(client, "_session", None), "last_status", None)
        if status in (401, 403):
            raise TokenError(f"Gateway API: oauth refresh rejected ({status})") from err
        raise RuntimeError(f"Gateway API: oauth refresh failed (HTTP {status})") from err


def _gateway_get(client: Client, url: str) -> Any:
    """GET na gateway API; HTTP 401/403 to TokenError, nie "pusta odpowiedz"."""
    response = client.get(url)
    status = getattr(response, "status_code", None)
    if status in (401, 403):
        raise TokenError(f"Gateway API: HTTP {status} for {url}")
    return response


def _ref_id(ref: Any) -> Any:
    return ref.get("Id") if isinstance(ref, dict) else None


def _gateway_lookup(
    client: Client, url: str, key: str, label: Callable[[dict], str]
) -> dict[Any, str]:
    """Slownik Id -> etykieta z listy gateway API; pusty przy bledzie."""
    try:
        return {item["Id"]: label(item) for item in client.get(url).json().get(key, [])}
    except Exception:  # noqa: BLE001 — opcjonalne dane, uwagi i bez nich
        return {}


def _map_notes(
    notes: list[dict], categories: dict[Any, str], teachers: dict[Any, str]
) -> list[dict[str, Any]]:
    """Surowe uwagi z gateway API -> lista dictow od najnowszej."""
    mapped = [
        {
            "id": n.get("Id"),
            "date": (n.get("Date") or "")[:10],
            "text": (n.get("Text") or "").strip(),
            "kind": _NOTE_KINDS.get(n.get("Positive"), "other"),
            "category": categories.get((n.get("Category") or {}).get("Id"), ""),
            "teacher": teachers.get((n.get("Teacher") or {}).get("Id"), ""),
        }
        for n in notes
    ]
    return sorted(mapped, key=lambda n: (n["date"], n["id"] or 0), reverse=True)


_GATEWAY_LESSONS = f"{librus_urls.GATEWAY_API_URL}/2.0/Lessons"
_GATEWAY_SUBJECTS = f"{librus_urls.GATEWAY_API_URL}/2.0/Subjects"

# Typy frekwencji w gateway API (jak librus_apix.attendance).
_ATTENDANCE_TYPES = {
    "1": "nb", "2": "sp", "3": "u", "4": "zw",
    "100": "ob", "1266": "wy", "2022": "k", "2829": "sz",
}
# Definicja jak w librus-apix (frekwencja ogolna): obecny = ob/sp/wy,
# mianownik = wszystkie wpisy. Ta sama na poziomie przedmiotu, wiec suma
# per przedmiot = calosc. Jesli % odbiega od Librusa, pokretlem jest
# traktowanie k/sz/zw.
_ATTENDED = frozenset({"ob", "sp", "wy"})
_UNKNOWN_SUBJECT = "(nieznany przedmiot)"
# Gdyby Lesson.Id bylo instancja lekcji (setki ID), fallback per element
# zrobilby setki zapytan — powyzej limitu poddajemy sie (None).
_MAX_LESSON_LOOKUPS = 30


def _pct(present: int, total: int) -> float | None:
    return round(present / total * 100.0, 2) if total else None


def _attendance_stats(
    attendances: list[dict],
    lesson_subject: dict[Any, str],
    current_semester: int,
) -> dict[str, Any]:
    """Frekwencja ogolna (per semestr) i per przedmiot z wpisow gateway API."""
    sem: dict[int, list[int]] = {1: [0, 0], 2: [0, 0]}
    subjects: dict[str, list[int]] = {}
    for a in attendances:
        kind = _ATTENDANCE_TYPES.get(str((a.get("Type") or {}).get("Id")), "")
        attended = kind in _ATTENDED
        subject = lesson_subject.get((a.get("Lesson") or {}).get("Id"), _UNKNOWN_SUBJECT)
        bucket = subjects.setdefault(subject, [0, 0])
        bucket[0] += attended
        bucket[1] += 1
        if (semester := a.get("Semester")) in sem:
            sem[semester][0] += attended
            sem[semester][1] += 1
    present = sem[1][0] + sem[2][0]
    total = sem[1][1] + sem[2][1]
    overall = {
        "semester_1": _pct(*sem[1]),
        "semester_2": _pct(*sem[2]),
        "total": _pct(present, total),
    }
    overall["current"] = overall["semester_1" if current_semester == 1 else "semester_2"]
    return {
        "overall": overall,
        "by_subject": {
            name: {"present": p, "missed": t - p, "total": t, "frequency": _pct(p, t)}
            for name, (p, t) in sorted(subjects.items())
        },
    }


_ATTACHMENT_PATH_RE = re.compile(r"^/wiadomosci/pobierz_zalacznik/[0-9]+/[0-9]+$")
_ATTACHMENT_MAX_REDIRECTS = 3
_MESSAGES_MAX_PAGES = 5
_ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024
_ATTACHMENT_NAME_MAX = 200
_REDIRECT_CODES = (301, 302, 303, 307, 308)
_KEEP_METHOD_CODES = (307, 308)
_HTML_PREFIXES = (b"<html", b"<!doctype", b"<head")
_LOGIN_HINTS = ("login", "loguj", "logowanie", "autoryzacja", "oauth/authorize")


class AttachmentDownloadError(Exception):
    """Pobranie zalacznika przerwane (obcy host, HTML zamiast pliku, petla)."""


def attachment_path(attachment_url: str) -> str | None:
    """Sciezka zalacznika Librusa albo None, gdy adres jest inny.

    Dopuszczamy tylko `/wiadomosci/pobierz_zalacznik/<id>/<id>` (z prefiksem
    `https://synergia.librus.pl` albo bez) — nic wiecej nie opusci Home Assistant
    z ciasteczkami sesji.
    """
    path = attachment_url.strip()
    prefix = librus_urls.BASE_URL
    if path.startswith(prefix):
        path = path[len(prefix):]
    return path if _ATTACHMENT_PATH_RE.fullmatch(path) else None


def _is_librus_url(url: str) -> bool:
    """True tylko dla https, portu 443 i hosta librus.pl albo *.librus.pl.

    `urlsplit` i parser `requests`/urllib3 inaczej traktuja `\\` i `@`
    (`https://evil.com\\@a.librus.pl/` laczy sie z evil.com), wiec adresy z
    takimi znakami odrzucamy, a host liczymy parserem transportu (urllib3).
    """
    if not url or any(ord(c) <= 0x20 or ord(c) == 0x7F or c == "\\" for c in url):
        return False
    try:
        parsed = urllib3_parse_url(url)
        prepared = requests.Request("GET", url).prepare().url or ""
        host_prepared = (urllib3_parse_url(prepared).host or "").lower()
    except Exception:  # noqa: BLE001 - kazdy blad parsera = adres odrzucony
        return False
    host = (parsed.host or "").lower()
    if (
        parsed.scheme != "https"
        or parsed.auth is not None
        or "@" in url.split("//", 1)[-1].split("/", 1)[0]
        or parsed.port not in (None, 443)
        or host != host_prepared
    ):
        return False
    return host == "librus.pl" or host.endswith(".librus.pl")


def _read_attachment_body(response: Any) -> tuple[bytes, str]:
    """Tresc ostatecznej odpowiedzi (2xx, niepusta, do 25 MB) i jej Content-Type."""
    if not 200 <= response.status_code < 300:
        raise AttachmentDownloadError(f"odpowiedz HTTP {response.status_code}")
    try:
        declared = int(response.headers.get("Content-Length", 0))
    except (TypeError, ValueError):
        declared = 0
    if declared > _ATTACHMENT_MAX_BYTES:
        raise AttachmentDownloadError("zalacznik za duzy")
    chunks: list[bytes] = []
    size = 0
    try:
        for chunk in response.iter_content(65536):
            size += len(chunk)
            if size > _ATTACHMENT_MAX_BYTES:
                raise AttachmentDownloadError("zalacznik za duzy")
            chunks.append(chunk)
    finally:
        response.close()
    body = b"".join(chunks)
    if not body:
        raise AttachmentDownloadError("pusta odpowiedz")
    content_type = (
        response.headers.get("Content-Type", "application/octet-stream").split(";")[0].strip()
    )
    return body, content_type


def _strip_cc_cf(text: str) -> str:
    return "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf"))


def _attachment_filename(content_disposition: str, path: str) -> str:
    """Nazwa pliku z Content-Disposition, bezpieczna jako nazwa lokalna.

    `filename*` (RFC 2231) ma pierwszenstwo przed `filename`; obslugiwane jest
    tez RFC 2047. Wynik bez sciezek, `..`, `:`, znakow Cc/Cf (bidi), do 200 znakow.
    """
    name = ""
    if content_disposition:
        header = content_disposition
        star = re.search(r"filename\*\s*=\s*([^;]+)", content_disposition, re.I)
        if star:
            header = f"attachment; filename*={star.group(1).strip()}"
        msg = email.message.Message()
        msg["Content-Disposition"] = header
        name = msg.get_filename() or ""
        if not star:
            try:
                # requests dekoduje naglowki jako latin-1; Librus wysyla surowe UTF-8.
                name = name.encode("latin-1").decode("utf-8")
            except (UnicodeDecodeError, UnicodeEncodeError):
                pass
        if "=?" in name:
            try:
                name = str(email.header.make_header(email.header.decode_header(name)))
            except Exception:  # noqa: BLE001
                pass
    name = _strip_cc_cf(name).replace("\\", "/").rsplit("/", 1)[-1]
    name = name.replace(":", "")
    name = re.sub(r"\.{2,}", ".", name).strip().lstrip(".")
    if len(name) > _ATTACHMENT_NAME_MAX:
        stem, ext = os.path.splitext(name)
        ext = ext[:20]
        name = stem[: _ATTACHMENT_NAME_MAX - len(ext)] + ext
    return name or path.rsplit("/", 1)[-1] or "attachment"


def isolated_client() -> Client:
    """Nowy klient librus-apix z wlasnym tokenem i sloikiem ciasteczek.

    `Client(extra_cookies=RequestsCookieJar())` i `new_client(token=Token())`
    maja mutowalne wartosci domyslne — bez tego wszystkie konta w procesie HA
    dziela jeden sloik (z `oauth_token`) i zapytanie jednego dziecka moze pojsc
    z ciasteczkami drugiego (procaktomasz/LibrusSynergiaHA#45).
    """
    client = new_client(token=Token())
    client.cookies = RequestsCookieJar()
    session = client._session
    orig_request = session.request

    def _request(method: str, url: str, **kwargs: Any) -> Any:
        # Bez timeoutu jedno zawieszone polaczenie blokuje odswiezanie do
        # restartu HA (requests domyslnie czeka bez limitu).
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = _REQUEST_TIMEOUT
        response = orig_request(method, url, **kwargs)
        # Biblioteka nie ujawnia kodu odpowiedzi przy bledzie (np. refresh_oauth).
        session.last_status = response.status_code
        return response

    session.request = _request
    # Biblioteka owija kazde zapytanie w `with self._session as s`, co zamyka
    # pule polaczen po kazdym GET-cie. No-op daje keep-alive w obrebie cyklu;
    # prawdziwe zamkniecie robi close_client() na koncu cyklu.
    session.close = lambda: None
    return client


def close_client(client: Client | None) -> None:
    """Zamknij pule polaczen klienta (prawdziwe `Session.close`, nie no-op)."""
    if client is None:
        return
    try:
        requests.Session.close(client._session)
    except Exception:  # noqa: BLE001 — sprzatanie nie moze przerwac cyklu
        _LOGGER.debug("Closing Librus connections failed", exc_info=True)


def _token_still_valid(client: Client) -> bool | None:
    """Sonda sesji na stronie informacji o uczniu.

    True — sesja dziala; False — TokenError (martwa sesja); None — nie wiemy
    (timeout, blad sieci, zly format): nie wolno ani wymuszac reauth, ani
    uznawac modulu za niedostepny.
    """
    try:
        get_student_information(client)
    except TokenError:
        return False
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Session probe inconclusive", exc_info=True)
        return None
    return True


def _current_semester() -> int:
    """Return current Polish school-year semester (1 or 2).

    Semester 1: September (9) - January (1).
    Semester 2: February (2) - June (6).
    July/August are summer break - we return 2 (last semester of the year).
    """
    m = dt_util.now().date().month
    return 1 if m >= 9 or m == 1 else 2


@dataclass
class AuthState:
    """Stan logowania konta, ktory musi przezyc ponowne tworzenie klienta.

    HA tworzy `LibrusApiClient` od nowa przy kazdej probie setupu
    (ConfigEntryNotReady), wiec backoff i liczniki trzymamy poza nim
    (`hass.data[DOMAIN][entry_id]`).
    """

    failures: int = 0
    blocked_until: float = 0.0
    no_access: dict[str, float] = field(default_factory=dict)
    no_access_count: dict[str, int] = field(default_factory=dict)


# Etykiety `_with_retry`, ktorych "Brak dostepu" nie blokuje: uslugi na zadanie
# (uzytkownik chce wynik), strona informacji o uczniu (sonda sesji) i oceny.
_NO_BLOCK_LABELS = frozenset({
    "message_content", "attachment", "student information",
    "grades",  # oceny same obsluguja brak modulu (zwracaja [])
})


class LibrusApiClient:
    """Class to interface with the Librus API."""

    # Blokada ponownego logowania po odrzuceniu hasla (s): 5 min, x2, max 2 h.
    AUTH_BACKOFF_START = 300
    AUTH_BACKOFF_MAX = 7200
    # Blokada modulu bez dostepu (s): pierwszy raz godzina, przy powtorce doba.
    NO_ACCESS_FIRST = 3600
    NO_ACCESS_REPEAT = 24 * 3600

    def __init__(
        self,
        username: str,
        password: str,
        *,
        rng: random.Random | None = None,
        humanize: bool = True,
        auth_state: AuthState | None = None,
    ) -> None:
        """Initialize the client.

        Args:
            username: Librus login.
            password: Librus password.
            rng: Optional `random.Random` for deterministic User-Agent
                selection (testing) or per-entry stable choice (seed by
                entry_id at the call site).
            humanize: When False, skip the headers patch entirely so the
                library uses its built-in defaults. Used by the OptionsFlow
                "humanize=off" debug switch.
        """
        self.username = username
        self.password = password
        self._client: Client | None = None
        self._token: Any | None = None
        self._auth_lock = asyncio.Lock()
        # Odrzucone hasla z rzedu, koniec blokady logowania i moduly bez
        # dostepu (monotonic) — we wspolnym AuthState (przezywa retry setupu).
        self._auth_state = auth_state or AuthState()
        # Cykl mial fetchery pominiete z powodu logowania/przerwy (patrz koordynator).
        self._login_skipped = False
        # Sekcje (np. "schedule"), ktorych ostatnie pobranie bylo czesciowe.
        self._partial: set[str] = set()
        # Sekcje, ktorych ostatnie pobranie przeszlo przez parser z biblioteki
        # (`fallback_used`): dane sa, ale zdarzen z tego cyklu nie wysylamy —
        # sklejone wpisy wygladalyby jak nowe. Trafiaja tez do `_partial`.
        self._fallback_used: set[str] = set()
        self._rng = rng or random.Random()
        # Konto bez modulu ocen (LukMaverick/LibrusSynergiaHA#10) — loguj raz.
        self._grades_module_missing = False
        # Zachowanie z ostatniego pobrania strony ocen (async_get_behavior).
        self._behavior: dict[str, Any] | None = None
        # Semestr ustalony przy ostatnim pobraniu ocen (None = oceny sie nie pobraly).
        self._grades_semester: int | None = None
        # Srednie Librusa z tego samego pobrania (async_get_librus_averages).
        self._librus_avg: dict[str, dict[str, float | None]] | None = None
        # Szkola bez uwag w gateway API — ostrzegaj raz, potem debug.
        self._notes_warned = False
        # Slowniki gateway dla zadan od nauczycieli: zasob -> (czas, {Id: wartosc}).
        self._hw_dicts: dict[str, tuple[float, dict[Any, Any], bool]] = {}
        self._attendance_warned = False
        self._attendance_stats_logged = False
        self._humanize = humanize
        # UA wybrany raz przy starcie integracji — przeglądarka też nie
        # zmienia UA mid-session. Stabilny do reloadu.
        self._user_agent = pick_user_agent(self._rng)
        self._headers = build_headers(self._user_agent)
        _LOGGER.debug(
            "Librus client created for %s with User-Agent=%s, humanize=%s",
            username, self._user_agent, humanize,
        )

    def _apply_headers(self) -> None:
        """Patch the global librus_apix.urls.HEADERS dict with our headers.

        The library reads headers via `s.headers = urls.HEADERS` (reference
        to a module-level dict) in every HTTP method. By replacing the
        dict's contents (not rebinding the name) we propagate our browser-
        like headers through all library calls without modifying the lib.

        No-op when `humanize=False` — the library keeps its built-in UA.
        Idempotent — safe to call before every fetch. With multiple config
        entries the global dict can race; we accept this since both
        entries' headers are realistic (anti-bot won't notice the swap).
        """
        if not self._humanize:
            return
        librus_urls.HEADERS.clear()
        librus_urls.HEADERS.update(self._headers)

    @property
    def _auth_failures(self) -> int:
        return self._auth_state.failures

    @_auth_failures.setter
    def _auth_failures(self, value: int) -> None:
        self._auth_state.failures = value

    @property
    def _auth_blocked_until(self) -> float:
        return self._auth_state.blocked_until

    @_auth_blocked_until.setter
    def _auth_blocked_until(self, value: float) -> None:
        self._auth_state.blocked_until = value

    @property
    def _no_access(self) -> dict[str, float]:
        return self._auth_state.no_access

    @property
    def _no_access_count(self) -> dict[str, int]:
        return self._auth_state.no_access_count

    def take_partial(self) -> set[str]:
        """Sekcje z czesciowym pobraniem od ostatniego odbioru (czysci)."""
        partial, self._partial = self._partial, set()
        return partial

    def take_fallback(self) -> set[str]:
        """Sekcje pobrane parserem z biblioteki od ostatniego odbioru (czysci)."""
        used, self._fallback_used = self._fallback_used, set()
        return used

    def take_login_skipped(self) -> bool:
        """Czy od ostatniego odbioru jakis fetcher pominieto przez logowanie/przerwe."""
        skipped, self._login_skipped = self._login_skipped, False
        return skipped

    def credential_retry_delay(self) -> float | None:
        """Sekundy do kolejnej proby logowania po PIERWSZYM odrzuceniu hasla.

        Dzieki temu prawdziwie zmienione haslo nie czeka pelnego interwalu na
        reauth. None, gdy nie ma oczekujacego odrzucenia.
        """
        if self._auth_failures != 1:
            return None
        remaining = max(self._auth_blocked_until - time.monotonic(), 0.0)
        return remaining + self._rng.uniform(5.0, 30.0)

    def _reset_auth(self) -> None:
        """Reset authentication state to force re-authentication on next call."""
        close_client(self._client)
        self._client = None
        self._token = None

    def close_connections(self) -> None:
        """Zamknij pule polaczen po cyklu; sesja i token zostaja."""
        close_client(self._client)

    async def async_authenticate(self) -> bool:
        """Zaloguj do Librusa; porazke zglasza wyjatkiem.

        - `LibrusMaintenanceError` — przerwa serwisowa (nie liczona).
        - `LibrusTransientError` — siec/zly format odpowiedzi/blokada backoffem
          (nie liczone; stare dane zostaja).
        - `LibrusAuthError` — drugie z rzedu odrzucenie hasla.
        Pierwsze odrzucenie hasla tez daje `LibrusTransientError`, ale uruchamia
        backoff (5 min, x2, max 2 h) — kolejna proba logowania jest dopiero po nim.
        """
        seen_client = self._client
        async with self._auth_lock:
            if (
                self._client is not None
                and self._token
                and self._client is not seen_client
            ):
                return True  # inna korutyna zdazyla sie zalogowac
            now = time.monotonic()
            if now < self._auth_blocked_until:
                _LOGGER.debug(
                    "Pomijam logowanie %s po odrzuceniu hasla (ponowna proba za %d s)",
                    self.username, int(self._auth_blocked_until - now),
                )
                raise LibrusTransientError("login blocked by backoff")
            try:
                # Patch headers before initial token fetch too — the very
                # first request to /OAuth/Authorization uses urls.HEADERS.
                self._apply_headers()
                loop = asyncio.get_running_loop()
                close_client(self._client)  # zastepowany klient nie moze wyciekac
                self._client = await loop.run_in_executor(None, isolated_client)
                self._token = await loop.run_in_executor(
                    None, self._client.get_token, self.username, self.password
                )
            except MaintananceError as err:
                _LOGGER.warning(
                    "Librus is in maintenance mode for %s — will not trigger reauth",
                    self.username,
                )
                self._reset_auth()
                self._block_login_briefly()
                raise LibrusMaintenanceError("Librus maintenance") from err
            except (AuthorizationError, TokenKeyError) as err:
                self._auth_failures += 1
                backoff = min(
                    self.AUTH_BACKOFF_START * 2 ** (self._auth_failures - 1),
                    self.AUTH_BACKOFF_MAX,
                )
                self._auth_blocked_until = time.monotonic() + backoff
                self._reset_auth()
                _LOGGER.error(
                    "Librus odrzucil logowanie %s (%d z rzedu, kolejna proba za %d min): %s",
                    self.username, self._auth_failures, backoff // 60, err,
                )
                if self._auth_failures >= 2:
                    raise LibrusAuthError("Librus rejected the credentials twice") from err
                raise LibrusTransientError("credentials rejected once") from err
            except Exception as err:  # noqa: BLE001 — siec, JSON, nieznany format
                self._reset_auth()
                _LOGGER.warning(
                    "Logowanie do Librusa nie powiodlo sie (%s: %s) — nie liczone",
                    type(err).__name__, err,
                )
                _LOGGER.debug("Login failure traceback", exc_info=True)
                self._block_login_briefly()
                raise LibrusTransientError(str(err)) from err
            self._auth_failures = 0
            self._auth_blocked_until = 0.0
            _LOGGER.debug("Authentication successful for %s", self.username)
            return True

    def _block_login_briefly(self) -> None:
        """Krotka blokada po chwilowym bledzie logowania (bez licznika porazek).

        Bez niej kazdy kolejny fetcher w cyklu logowalby sie od nowa.
        """
        self._auth_blocked_until = max(
            self._auth_blocked_until, time.monotonic() + _TRANSIENT_LOGIN_BLOCK
        )

    def _block_no_access(self, label: str) -> None:
        """Pomijaj modul `label`: godzine przy pierwszym razie, dobe przy powtorce."""
        count = self._no_access_count.get(label, 0) + 1
        self._no_access_count[label] = count
        duration = self.NO_ACCESS_FIRST if count == 1 else self.NO_ACCESS_REPEAT
        self._no_access[label] = time.monotonic() + duration
        if count == 1:
            _LOGGER.info(
                "Konto %s nie ma dostepu do modulu '%s' (Librus: Brak dostepu "
                "przy dzialajacej sesji) — pomijam go na %d min",
                self.username, label, duration // 60,
            )
        else:
            _LOGGER.debug("Nadal brak dostepu do modulu '%s' — kolejne %d h", label, duration // 3600)

    async def _with_retry(
        self,
        label: str,
        work: Callable[[Client], T],
    ) -> T | None:
        """Run a sync librus-apix call with auth handling.

        `work` runs in the default executor. Behaviour:

        - Aktywna blokada modulu (patrz nizej) -> None bez zapytania.
        - Przerwa serwisowa / chwilowy blad logowania -> None, nie liczone.
        - TokenError na kliencie sprzed tego wywolania: wygasla sesja —
          re-login i jedna ponowna proba.
        - TokenError na kliencie, ktory to wywolanie wlasnie zalogowalo: sonda
          sesji. Martwa -> LibrusAuthError (koordynator: reauth); dziala ->
          "Brak dostepu" do modulu: None i blokada (nie dla uslug na zadanie).
        - Kazdy inny wyjatek (np. ParseError, timeout) -> None, bez resetu
          logowania i bez ponowienia; koordynator zostaje przy cache.
        """
        until = self._no_access.get(label)
        if until is not None:
            if time.monotonic() < until:
                return None
            del self._no_access[label]  # licznik zostaje: powtorka = doba

        fresh_client: Client | None = None
        for attempt in range(2):
            client: Client | None = None
            try:
                if not self._client or not self._token:
                    await self.async_authenticate()
                    fresh_client = self._client
                client = self._client
                # Apply browser-like headers before every request — the
                # library uses a global `urls.HEADERS` dict, so we patch
                # it idempotently per call.
                self._apply_headers()
                loop = asyncio.get_running_loop()
                result = await loop.run_in_executor(None, work, client)
                self._no_access_count.pop(label, None)
                return result
            except LibrusMaintenanceError:
                _LOGGER.info("Librus maintenance — skipping %s", label)
                self._login_skipped = True
                return None
            except LibrusTransientError as err:
                _LOGGER.debug("Chwilowy blad logowania przy %s: %s", label, err)
                self._login_skipped = True
                return None
            except LibrusAuthError:
                raise
            except TokenError:
                if client is None or client is not fresh_client:
                    _LOGGER.warning(
                        "Token expired fetching %s (attempt %d/2), re-authenticating...",
                        label, attempt + 1,
                    )
                    # Inna korutyna mogla w miedzyczasie zalogowac nowego klienta.
                    if self._client is client:
                        self._reset_auth()
                    continue
                loop = asyncio.get_running_loop()
                valid = await loop.run_in_executor(None, _token_still_valid, client)
                if valid is None:
                    _LOGGER.warning(
                        "Nie mozna rozstrzygnac, czy sesja dziala (%s) — pomijam",
                        label,
                    )
                    return None
                if valid is False:
                    self._reset_auth()
                    raise LibrusAuthError(
                        f"Session invalid right after login fetching {label}"
                    )
                if label not in _NO_BLOCK_LABELS:
                    self._block_no_access(label)
                return None
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Failed to get %s: %s: %s", label, type(err).__name__, err)
                _LOGGER.debug("Traceback for failed %s", label, exc_info=True)
                return None
        return None

    async def async_get_behavior(self) -> dict[str, Any] | None:
        """Zachowanie z ostatniego pobrania ocen (odbior czysci bufor).

        `{}` — strona ocen bez zachowania; None — oceny sie nie pobraly
        (koordynator zostawia wtedy cache).
        """
        behavior, self._behavior = self._behavior, None
        return behavior

    @property
    def grades_semester(self) -> int | None:
        """Biezacy semestr ustalony z danych ostatniego pobrania ocen, albo None."""
        return self._grades_semester

    async def async_get_librus_averages(
        self,
    ) -> dict[str, dict[str, float | None]] | None:
        """Srednie Librusa z ostatniego pobrania ocen (odbior czysci bufor).

        `{}` — strona ocen bez srednich; None — oceny sie nie pobraly
        (koordynator zostawia wtedy cache).
        """
        averages, self._librus_avg = self._librus_avg, None
        return averages

    async def async_get_grades(self) -> list[dict[str, Any]] | None:
        """Get grades from Librus."""
        month_semester = _current_semester()
        self._behavior = None
        self._librus_avg = None
        self._grades_semester = None
        self._partial.discard("grades")

        def _work(client: Client) -> list[dict[str, Any]]:
            # Zachowanie jest na tej samej stronie co oceny — zapamietaj HTML
            # odpowiedzi zamiast pobierac strone drugi raz.
            pages: list[str] = []
            orig_post = client.post

            def _post(url: str, data: dict[str, str]) -> Any:
                response = orig_post(url, data=data)
                if url == client.GRADES_URL:
                    pages.append(response.text)
                return response

            client.post = _post
            try:
                numeric_grades, avg_grades, descriptive_grades = get_grades(client, "all")
            except TokenError:
                # "Brak dostępu" przy ocenach: librus-apix zglasza to jako
                # TokenError, tak jak wygasly token. Konto bez modulu ocen
                # (np. zerowka) ma jednak wazny token — sprawdzamy to na
                # stronie informacji o uczniu. Wygasly token idzie dalej do
                # _with_retry (re-auth).
                valid = _token_still_valid(client)
                if valid is False:
                    raise
                if valid is None:
                    return None  # sonda niejednoznaczna — nie zgadujemy
                if not self._grades_module_missing:
                    _LOGGER.info(
                        "Konto nie ma modułu ocen (Brak dostępu przy ważnym "
                        "tokenie) — oceny będą puste"
                    )
                    self._grades_module_missing = True
                self._behavior = {}
                self._librus_avg = {}
                self._grades_semester = month_semester
                return []
            finally:
                client.post = orig_post
            self._grades_module_missing = False
            self._behavior = (_parse_behavior(pages[-1]) if pages else None) or {}
            try:
                self._librus_avg = _librus_averages(avg_grades)
            except Exception:  # noqa: BLE001 — srednie Librusa sa opcjonalne
                _LOGGER.debug("Nie udało się odczytać średnich z Librusa", exc_info=True)
                self._librus_avg = {}
            # Oceny punktowe sa na tej samej stronie — bez drugiego zapytania.
            try:
                point_grades = _parse_point_grades(pages[-1]) if pages else []
            except Exception:  # noqa: BLE001 — opcjonalne dane nie psuja ocen
                # Oceny z biblioteki zostaja, ale cykl jest niepelny: koordynator
                # nie seeduje "grades" i dokleja punktowe z poprzedniego cyklu.
                _LOGGER.debug("Nie udało się odczytać ocen punktowych", exc_info=True)
                self._partial.add("grades")
                point_grades = []
            current_sem = _grades_semester(
                numeric_grades, descriptive_grades, self._librus_avg or {},
                point_grades, month_semester,
            )
            self._grades_semester = current_sem
            _LOGGER.debug("Filtrowanie ocen dla semestru %d", current_sem)

            all_grades: list[dict[str, Any]] = []

            for subject_grades in numeric_grades:
                for subject, grades_list in subject_grades.items():
                    subject = " ".join(subject.split()).lower()
                    for grade in grades_list:
                        if grade.semester != current_sem:
                            continue
                        # Nie używamy `grade.value` / `grade.counts` /
                        # `grade.weight` z biblioteki — przy braku linii
                        # "Licz do średniej" w tooltipie zwraca False / 0 /
                        # "Does not count" zamiast "brak informacji".
                        _desc_raw = getattr(grade, "desc", "") or ""
                        _parsed = _parse_descriptive_desc(_desc_raw)
                        counts, weight = _tooltip_counts_and_weight(_desc_raw)
                        scale, percent = parse_grade_value(
                            grade.grade, {"category": grade.category}
                        )
                        all_grades.append({
                            "subject": subject,
                            "grade": grade.grade,
                            "value": scale,
                            "percent": percent,
                            "counts": counts,
                            "weight": weight,
                            "date": grade.date,
                            "category": grade.category,
                            "description": _parsed.get("Poprawa oceny", ""),
                            "description_text": _grade_description_text(_desc_raw),
                            "title": _parsed.get("Komentarz", ""),
                            "comment": "",
                            "teacher": getattr(grade, "teacher", ""),
                            "semester": grade.semester,
                            "type": "numeric",
                        })

            for subject_grades in descriptive_grades:
                for subject, grades_list in subject_grades.items():
                    subject = " ".join(subject.split()).lower()
                    for desc_grade in grades_list:
                        if desc_grade.semester != current_sem:
                            continue
                        grade_val = desc_grade.grade.strip()
                        # Pusty symbol to wiersz podsumowania semestru z
                        # biblioteki. Reszta idzie do wyswietlenia, tez
                        # nienumeryczna (W/Z/N/OO) — wtedy value=None.
                        if not grade_val:
                            continue
                        desc = getattr(desc_grade, "desc", "") or ""
                        parsed = _parse_descriptive_desc(desc)
                        scale, percent = parse_grade_value(grade_val)
                        all_grades.append({
                            "subject": subject,
                            "grade": desc_grade.grade,
                            "value": scale,
                            "percent": percent,
                            # Librus nie podaje wagi ocen opisowych — None
                            # (nie wiemy), False wyrzucaloby je ze sredniej.
                            "counts": None,
                            "weight": None,
                            "date": desc_grade.date,
                            "category": (
                                parsed.get("Kategoria")
                                or parsed.get("Obszar")
                                or parsed.get("Umiejętność")
                                or parsed.get("Obszar oceniania")
                                or ""
                            ),
                            "description": "",
                            "description_text": _grade_description_text(desc),
                            "title": "",
                            "comment": parsed.get("Komentarz", ""),
                            "teacher": parsed.get("Nauczyciel") or getattr(desc_grade, "teacher", ""),
                            "semester": desc_grade.semester,
                            "type": "descriptive",
                        })

            return _merge_point_grades(all_grades, point_grades, current_sem)

        return await self._with_retry("grades", _work)

    async def async_get_messages(
        self,
        known_hrefs: frozenset[str] | None = None,
        unread_hrefs: frozenset[str] = frozenset(),
    ) -> list[dict[str, Any]] | None:
        """Get inbox message headers from Librus (delta fetch).

        Only headers are returned — body NOT fetched to avoid marking as read.
        Iterates pages 0..max_page; stops after the first page containing a
        message whose href is already in known_hrefs (previous sync). Returns
        every message of the pages fetched — new ones and known ones with
        their current values (e.g. `unread`) — so the coordinator can merge
        by href without extra requests.
        """
        def _work(client: Client) -> list[dict[str, Any]]:
            max_page = get_max_page_number(client)
            messages: list[dict[str, Any]] = []
            boundary_seen = False
            for page in range(max_page + 1):
                page_msgs = get_received(client, page)
                if not page_msgs:
                    break
                found_known = False
                for msg in page_msgs:
                    if known_hrefs and msg.href in known_hrefs:
                        found_known = True  # kolejne strony sa starsze — juz w cache
                    messages.append({
                        "author": msg.author,
                        "title": msg.title,
                        "date": msg.date,
                        "href": msg.href,
                        "unread": msg.unread,
                        "has_attachment": msg.has_attachment,
                    })
                boundary_seen = boundary_seen or found_known
                if boundary_seen:
                    # Znane nieprzeczytane, ktore nie wrocily na pobranych
                    # stronach, mogly zostac przesuniete (albo przeczytane):
                    # doczytaj kolejne strony, ale nie wiecej niz _MESSAGES_MAX_PAGES.
                    fetched = {m["href"] for m in messages}
                    if not (unread_hrefs - fetched) or page + 1 >= _MESSAGES_MAX_PAGES:
                        break
            return messages

        return await self._with_retry("messages", _work)

    async def async_get_student_information(self) -> Any | None:
        """Get student information from Librus."""
        return await self._with_retry("student information", get_student_information)

    async def async_get_schedule_events(
        self,
        months_ahead: int = 2,
        only_exams: bool = True,
        previous: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]] | None:
        """Pobierz wydarzenia z terminarza Librusa (od 1. dnia biezacego miesiaca).

        Args:
            months_ahead: Ile miesiecy w przod pobrac (1 = tylko biezacy, 2 = + nastepny).
            previous: Poprzednia lista (cache). Dla miesiaca, ktory sie nie
                pobral, wstawiamy z niej wpisy z tego miesiaca; None wracamy
                dopiero gdy nie udal sie zaden miesiac.
            only_exams: True = zwroc tylko sprawdziany/kartkowki (default, backwards compat).
                False = zwroc cały terminarz (sprawdziany, dni wolne, swieta, etc.) z polami
                `is_exam` i `is_day_off` na kazdym evencie.

        Returns:
            Lista dictow z polami: title, subject, category, date (YYYY-MM-DD),
            hour, day, href, is_exam, is_day_off (bez days_until — liczone przy odczycie).
        """
        today = _today()

        # Pobierz schedule dla biezacego + nastepnych miesiecy
        month_year_pairs: list[tuple[int, int]] = []
        for offset in range(months_ahead):
            target = today.replace(day=1) + timedelta(days=32 * offset)
            target = target.replace(day=1)
            month_year_pairs.append((target.month, target.year))

        def _work(client: Client) -> list[dict[str, Any]]:
            self._partial.discard("schedule")
            self._fallback_used.discard("schedule")
            events_raw: list[tuple[int, int, int, Any]] = []
            failed_months: list[tuple[int, int]] = []
            for idx, (month, year) in enumerate(month_year_pairs):
                if idx > 0:
                    # Human-like pause between consecutive month fetches
                    # — sync sleep is fine, we run inside run_in_executor.
                    time.sleep(self._rng.uniform(0.5, 3.0))
                try:
                    result, used_fallback = _fetch_schedule_month(
                        client, str(month), str(year)
                    )
                except TokenError:
                    raise  # bubble up to _with_retry for re-auth
                except Exception as ex:
                    _LOGGER.debug(
                        "Schedule fetch failed for %d/%d: %s", month, year, ex
                    )
                    failed_months.append((month, year))
                    continue
                if used_fallback:
                    self._fallback_used.add("schedule")
                # result: DefaultDict[int, List[Event]] — klucz = dzien miesiaca
                for day_num, day_events in result.items():
                    for event in day_events:
                        events_raw.append((month, year, day_num, event))

            upcoming: list[dict[str, Any]] = []
            for month, year, day_num, event in events_raw:
                try:
                    event_date = _date(year, month, day_num)
                except ValueError:
                    continue

                # Zastepstwo: przedmiot z konca tytulu (takze po sciezce awaryjnej).
                subject = substitution_subject(event.subject, event.title)
                # Szczegoly tooltipu bez "unknown", z wieloliniowym Opis.
                data_dict = clean_details(event.data)
                # Kody angielskie; calendar.py mapuje je na polskie tagi w summary.
                event_type = classify_event(
                    title=event.title or "",
                    subject=subject,
                    category=str(data_dict.get("Kategoria", "")),
                    type_=str(data_dict.get("Typ", "")),
                    description=str(data_dict.get("Opis", "")),
                    href=event.href or "",
                )
                is_day_off = is_day_off_type(event_type)
                is_exam = event_type in EXAM_TYPES

                if only_exams and not is_exam:
                    continue

                # Opis jest w `description`; w `details` nie trzymamy go drugi raz.
                details = {
                    k: v for k, v in data_dict.items() if v and k != "Opis"
                }

                upcoming.append({
                    "title": event.title,
                    "subject": subject,
                    "category": data_dict.get("Kategoria") or data_dict.get("Typ") or "",
                    "date": event_date.isoformat(),
                    "hour": event.hour or "",
                    "hour_to": getattr(event, "hour_to", "") or "",
                    "link": getattr(event, "link", "") or "",
                    "day_label": event.day or "",
                    "weekday": _WEEKDAYS_PL[event_date.weekday()],
                    "description": data_dict.get("Opis", ""),
                    "teacher": data_dict.get("Nauczyciel", ""),
                    "details": details,
                    "lesson_number": event.number,
                    "href": event.href or "",
                    "is_exam": is_exam,
                    "is_day_off": is_day_off,
                    "event_type": event_type,
                })

            if failed_months and len(failed_months) == len(month_year_pairs):
                raise RuntimeError("schedule: every month failed")
            if failed_months or "schedule" in self._fallback_used:
                self._partial.add("schedule")
            # Nieudany miesiac: wpisy z poprzedniej listy z tego miesiaca.
            for month, year in failed_months:
                prefix = f"{year:04d}-{month:02d}-"
                for old in previous or []:
                    old_date = old.get("date", "")
                    if not old_date.startswith(prefix):
                        continue
                    if only_exams and not old.get("is_exam"):
                        continue
                    upcoming.append(dict(old))

            upcoming.sort(key=lambda e: (e["date"], e.get("hour") or ""))
            return upcoming

        return await self._with_retry("schedule", _work)

    async def async_get_completed_lessons(
        self, days: int = 7
    ) -> list[dict[str, Any]] | None:
        """Tematy zrealizowanych lekcji z ostatnich `days` dni.

        Strona ma po 15 wpisow; dla numeru strony poza zakresem Librus zwraca
        ostatnia strone jeszcze raz, wiec konczymy na krotkiej stronie albo
        stronie bez nowych wierszy (limit `_COMPLETED_MAX_PAGES`). Bez
        `get_max_page_number` — to byloby dodatkowe zapytanie.

        Returns:
            Lista dictow od najnowszego dnia, w dniu po numerze lekcji.
        """
        today = _today()
        form = {
            "data1": (today - timedelta(days=days)).isoformat(),
            "data2": today.isoformat(),
            "filtruj_id_przedmiotu": -1,
            "porcjowanie_pojemnik1001": 1001,
        }

        def _work(client: Client) -> list[dict[str, Any]]:
            lessons: list[dict[str, Any]] = []
            seen: set[tuple] = set()
            for page in range(_COMPLETED_MAX_PAGES):
                response = client.post(
                    client.COMPLETED_LESSONS_URL,
                    data={**form, "numer_strony1001": page},
                )
                rows = _parse_completed_lessons(response.text)
                new = [
                    r for r in rows
                    if (r["date"], r["lesson_number"], r["subject"], r["topic"]) not in seen
                ]
                seen.update((r["date"], r["lesson_number"], r["subject"], r["topic"]) for r in new)
                lessons.extend(new)
                if len(rows) < _COMPLETED_PAGE_SIZE or not new:
                    break
            lessons.sort(key=lambda r: r["lesson_number"] or 99)
            lessons.sort(key=lambda r: r["date"], reverse=True)
            return lessons

        return await self._with_retry("completed_lessons", _work)

    async def async_get_homework(
        self, days_ahead: int = 30
    ) -> list[dict[str, Any]] | None:
        """Pobierz liste zadan domowych z terminem w najblizszych `days_ahead` dniach.

        Tylko lista (get_homework) — NIE wolamy homework_detail, zeby nie
        generowac dodatkowego ruchu ani sladow otwierania szczegolow.

        Returns:
            Lista dictow: subject (przedmiot), topic (temat zadania), category,
            teacher, task_date, due_date (ISO lub None), due_date_raw,
            href (bez days_until — liczone przy odczycie) —
            posortowana po due_date (None na koncu).
        """
        today = _today()
        date_from = today.isoformat()
        date_to = (today + timedelta(days=days_ahead)).isoformat()

        def _work(client: Client) -> list[dict[str, Any]]:
            result: list[dict[str, Any]] = []
            for hw in get_homework(client, date_from, date_to):
                due = _parse_librus_date(hw.completion_date)
                task = _parse_librus_date(hw.task_date)
                # librus-apix buduje Homework pozycyjnie z komorek wiersza:
                # `lesson` = komorka 0 (Przedmiot), `subject` = komorka 2 (Temat).
                result.append({
                    "subject": hw.lesson,
                    "topic": hw.subject,
                    "category": hw.category,
                    "teacher": hw.teacher,
                    "task_date": task.isoformat() if task else hw.task_date,
                    "due_date": due.isoformat() if due else None,
                    "due_date_raw": hw.completion_date,
                    "href": hw.href,
                })
            result.sort(key=lambda h: (h["due_date"] is None, h["due_date"] or ""))
            return result

        return await self._with_retry("homework", _work)

    async def async_get_timetable_events(
        self,
        weeks_ahead: int = 2,
        previous: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]] | None:
        """Pobierz plan lekcji z Librusa (timetable).

        Args:
            weeks_ahead: Ile tygodni w przod pobrac (1 = tylko biezacy).
            previous: Poprzednia lista (cache). Dla tygodnia, ktory sie nie
                pobral, wstawiamy z niej lekcje z tego tygodnia; None wracamy
                dopiero gdy nie udal sie zaden tydzien.

        Returns:
            Lista dictow z polami: subject, teacher, classroom, date (YYYY-MM-DD),
            time_from (HH:MM), time_to (HH:MM), weekday, lesson_number, info.
            None jesli blad.
        """
        today = _today()
        # Najblizszy poniedzialek (lub dzisiaj jesli to poniedzialek)
        monday = today - timedelta(days=today.weekday())

        def _work(client: Client) -> list[dict[str, Any]]:
            self._partial.discard("timetable")
            self._fallback_used.discard("timetable")
            lessons: list[dict[str, Any]] = []
            failed_weeks: list[_date] = []
            for week_offset in range(weeks_ahead):
                if week_offset > 0:
                    # Human-like pause between consecutive week fetches.
                    time.sleep(self._rng.uniform(0.5, 3.0))
                target_monday = monday + timedelta(weeks=week_offset)
                monday_dt = _dt.combine(target_monday, _dt.min.time())
                try:
                    week, used_fallback = _fetch_timetable_week(client, monday_dt)
                except TokenError:
                    raise
                except Exception as ex:
                    _LOGGER.debug(
                        "Timetable fetch failed for %s: %s", target_monday, ex
                    )
                    failed_weeks.append(target_monday)
                    continue
                if used_fallback:
                    self._fallback_used.add("timetable")
                # week to List[List[Period]] - lista dni, kazdy dzien lista lekcji
                for day_periods in week:
                    for period in day_periods:
                        try:
                            if not period.subject:
                                continue
                            lessons.append({
                                "subject": period.subject,
                                "teacher_and_classroom": period.teacher_and_classroom or "",
                                "date": period.date or "",
                                "time_from": period.date_from or "",
                                "time_to": period.date_to or "",
                                "weekday": period.weekday or "",
                                "lesson_number": period.number,
                                "info": dict(period.info) if period.info else {},
                                "struck": bool(getattr(period, "struck", False)),
                            })
                        except AttributeError:
                            continue

            if failed_weeks and len(failed_weeks) == weeks_ahead:
                raise RuntimeError("timetable: every week failed")
            if failed_weeks or "timetable" in self._fallback_used:
                self._partial.add("timetable")
            # Nieudany tydzien: lekcje z poprzedniej listy z tego tygodnia.
            for week_monday in failed_weeks:
                first, last = week_monday.isoformat(), (week_monday + timedelta(days=6)).isoformat()
                lessons.extend(
                    dict(old) for old in previous or []
                    if first <= old.get("date", "") <= last
                )

            lessons.sort(key=lambda l: (l["date"], l.get("time_from") or ""))
            return lessons

        return await self._with_retry("timetable", _work)

    async def async_get_attendance(self) -> list[dict[str, Any]] | None:
        """Pobierz wszystkie wpisy frekwencji (cały rok szkolny).

        Każdy wpis ma symbol Librusa (`nb`/`sp`/`u`/`zw`/`ob`/`wy`/`k`/`sz`).
        Płaska lista po obu semestrach + flag-owe pola dla łatwego filtrowania
        w sensorach (is_absence/is_late/is_unjustified/is_excused).
        """

        def _work(client: Client) -> list[dict[str, Any]]:
            per_sem = get_attendance(client, "all")  # List[List[Attendance]]
            flat: list[dict[str, Any]] = []
            for sem_list in per_sem:
                for entry in sem_list:
                    sym = entry.symbol or ""
                    flat.append({
                        "symbol": sym,
                        "type": entry.type or "",
                        "date": entry.date or "",
                        "subject": entry.subject or "",
                        "teacher": entry.teacher or "",
                        "period": entry.period,
                        "topic": entry.topic or "",
                        "semester": entry.semester,
                        "href": getattr(entry, "href", "") or "",
                        "excursion": bool(entry.excursion),
                        "is_present": sym == "ob",
                        "is_absence": sym in ("nb", "u"),
                        "is_unjustified": sym == "nb",
                        "is_excused": sym == "u",
                        "is_late": sym == "sp",
                        "is_release": sym == "zw",
                    })
            flat.sort(key=lambda e: e["date"])
            return flat

        return await self._with_retry("attendance", _work)

    async def async_get_announcements(self) -> list[dict[str, Any]] | None:
        """Pobierz ogłoszenia systemowe szkoły.

        Pola: `title`, `author`, `description`, `date`. Lista posortowana
        chronologicznie (najnowsze pierwsze).
        """

        def _work(client: Client) -> list[dict[str, Any]]:
            items = get_announcements(client)
            return [
                {
                    "title": a.title or "",
                    "author": a.author or "",
                    "description": a.description or "",
                    "date": a.date or "",
                }
                for a in items
            ]

        return await self._with_retry("announcements", _work)

    async def async_get_notes(self) -> list[dict[str, Any]] | None:
        """Pobierz uwagi ucznia z gateway API Librusa (`Notes`).

        Pola: `id`, `date` (YYYY-MM-DD), `text`, `kind`
        (positive/negative/neutral/other), `category`, `teacher`. Lista od
        najnowszej. GET na JSON API nie powinien niczego oznaczac jako
        przeczytane (w odroznieniu od otwierania wiadomosci) — niesprawdzone
        na licznikach "nowych" uwag w Librusie.

        Bledna odpowiedz `Notes` (np. szkola bez modulu uwag) daje None bez
        wyjatku — wyjatek w _with_retry resetowalby logowanie co cykl.
        """

        def _work(client: Client) -> list[dict[str, Any]] | None:
            _refresh_oauth(client)
            try:
                payload = _gateway_get(client, _GATEWAY_NOTES).json()
            except ValueError:
                payload = None
            notes = payload.get("Notes") if isinstance(payload, dict) else None
            if notes is None:
                log = _LOGGER.debug if self._notes_warned else _LOGGER.warning
                log("Uwagi: brak pola 'Notes' w odpowiedzi gateway API: %s", str(payload)[:200])
                self._notes_warned = True
                return None
            if not notes:
                return []
            categories = _gateway_lookup(
                client, _GATEWAY_NOTE_CATEGORIES, "Categories",
                lambda c: c.get("CategoryName", ""),
            )
            teachers = _gateway_lookup(
                client, librus_urls.GATEWAY_API_USERS, "Users",
                lambda u: f"{u.get('FirstName', '')} {u.get('LastName', '')}".strip(),
            )
            return _map_notes(notes, categories, teachers)

        return await self._with_retry("notes", _work)

    def _homework_dictionary(
        self, client: Client, resource: str, list_key: str,
        value: Callable[[dict], Any], needed: set[Any],
    ) -> dict[Any, Any]:
        """Slownik Id -> wartosc z gateway API, z cache w kliencie.

        Pobierany raz na 24 h. Brak potrzebnego Id (nowa kategoria, nauczyciel)
        odswieza go wczesniej, ale najwyzej co 6 h; nieudane pobranie (blad HTTP,
        zly JSON) tez jest pamietane 6 h, zeby nie ponawiac go co cykl.
        """
        cached = self._hw_dicts.get(resource)
        now = time.monotonic()
        if cached is not None:
            stamp, data, failed = cached
            age = now - stamp
            if failed:
                if age < _HOMEWORK_DICT_RETRY:
                    return data
            elif age < _HOMEWORK_DICT_TTL and (
                needed <= data.keys() or age < _HOMEWORK_DICT_RETRY
            ):
                return data
        try:
            response = client.get(f"{_GATEWAY_V2}/{resource}")
            status = getattr(response, "status_code", None)
            if isinstance(status, int) and status >= 400:
                raise ValueError(f"HTTP {status}")
            entries = response.json().get(list_key)
            if not isinstance(entries, list):
                raise ValueError(f"brak listy {list_key}")
            fresh = {e["Id"]: value(e) for e in entries if isinstance(e, dict) and "Id" in e}
        except Exception as err:  # noqa: BLE001 — slownik jest opcjonalny
            _LOGGER.debug("Zadania od nauczycieli: slownik %s niedostepny: %s", resource, err)
            previous = cached[1] if cached else {}
            self._hw_dicts[resource] = (now, previous, True)
            return previous
        self._hw_dicts[resource] = (now, fresh, False)
        return fresh

    async def async_get_homework_assignments(
        self,
    ) -> list[dict[str, Any]] | _GatewayBlocked | None:
        """Lista zadan od nauczycieli z gateway API (`HomeWorkAssignments`).

        Tylko lista JSON (nigdy `homework_detail`). Pola: `id` (`str(int(Id))`),
        `topic`, `content` (pelna tresc), `subject`, `category`, `teacher`
        ("Imie Nazwisko"; format kolumny HTML nie jest znany), `task_date`,
        `due_date` (ISO albo None), `read` (czy ktos z uczniow juz przeczytal —
        flaga z API; tylko do statystyki debug).

        401/403 na liscie (po udanym `refresh_oauth`) albo kod bledu dostepu w
        JSON-ie to konto bez modulu (np. rodzica), nie wygasla sesja: blokada
        modulu (`_block_no_access`) i `GATEWAY_BLOCKED`, bez resetu logowania.
        401/403 z samego `refresh_oauth` idzie zwykla sciezka `TokenError`
        (tez konczy sie blokada albo reauth). Pusta lista `[]` to naprawde brak
        zadan. Inny blad albo brak pola: `None`, bez blokady.
        """
        label = "homework_assignments"

        def _work(client: Client) -> Any:
            _refresh_oauth(client)
            response = client.get(_GATEWAY_HOMEWORK)
            status = getattr(response, "status_code", None)
            if status in (401, 403):
                return GATEWAY_BLOCKED
            if isinstance(status, int) and status >= 400:
                _LOGGER.debug("Zadania od nauczycieli: HTTP %s", status)
                return None
            try:
                payload = response.json()
            except ValueError:
                payload = None
            raw = payload.get("HomeWorkAssignments") if isinstance(payload, dict) else None
            if raw is None:
                code = str(payload.get("Code") or "").lower() if isinstance(payload, dict) else ""
                if any(word in code for word in _HOMEWORK_ACCESS_CODES):
                    return GATEWAY_BLOCKED
                _LOGGER.debug(
                    "Zadania od nauczycieli: brak pola 'HomeWorkAssignments': %s",
                    str(payload)[:200],
                )
                return None
            if not isinstance(raw, list):
                return None
            raw = [z for z in raw if isinstance(z, dict)]
            if not raw:
                return []

            def _ids(field: str) -> set[Any]:
                return {_ref_id(z.get(field)) for z in raw} - {None}

            lessons = self._homework_dictionary(
                client, "Lessons", "Lessons", lambda e: _ref_id(e.get("Subject")),
                _ids("Lesson"),
            )
            subjects = self._homework_dictionary(
                client, "Subjects", "Subjects", lambda e: (e.get("Name") or "").strip(),
                {lessons.get(i) for i in _ids("Lesson")} - {None},
            )
            categories = self._homework_dictionary(
                client, "HomeWorkAssignments/Categories", "Categories",
                lambda e: (e.get("CategoryName") or e.get("Name") or "").strip(),
                _ids("Category"),
            )
            users = self._homework_dictionary(
                client, "Users", "Users",
                lambda e: f"{e.get('FirstName', '')} {e.get('LastName', '')}".strip(),
                _ids("Teacher"),
            )
            items: list[dict[str, Any]] = []
            for z in raw:
                hw_id = normalize_homework_id(z.get("Id"))
                if hw_id is None:
                    continue
                due = (z.get("DueDate") or "")[:10]
                try:
                    _date.fromisoformat(due)
                except ValueError:
                    due = ""
                items.append({
                    "id": hw_id,
                    "topic": (z.get("Topic") or "").strip(),
                    "content": (z.get("Text") or "").strip(),
                    "subject": subjects.get(lessons.get(_ref_id(z.get("Lesson"))), ""),
                    "category": categories.get(_ref_id(z.get("Category")), ""),
                    "teacher": users.get(_ref_id(z.get("Teacher")), ""),
                    "task_date": (z.get("Date") or "")[:10],
                    "due_date": due or None,
                    "read": bool(z.get("StudentsWhoRead")),
                })
            return items

        # `_with_retry` zeruje licznik blokad po kazdym zakonczonym `_work`; bez
        # przywrocenia powtorna blokada trwalaby zawsze godzine zamiast doby.
        prior_count = self._no_access_count.get(label, 0)
        result = await self._with_retry(label, _work)
        if result is GATEWAY_BLOCKED:
            self._no_access_count[label] = prior_count
            self._block_no_access(label)
            return GATEWAY_BLOCKED
        if result is None and time.monotonic() < self._no_access.get(label, 0.0):
            return GATEWAY_BLOCKED  # blokada aktywna albo ustawiona przez _with_retry
        return result

    async def async_get_attendance_stats(self) -> dict[str, Any] | None:
        """Frekwencja z gateway API: `overall` (semestry) i `by_subject`.

        Lista HTML frekwencji ma tylko nieobecnosci/spoznienia, bez obecnosci,
        wiec liczona z niej frekwencja zawsze wychodzila 0. Gateway
        `Attendances` ma wszystkie wpisy; przedmiot przez hurtowe `Lessons`
        i `Subjects` (3 zapytania), brakujace lekcje pojedynczo (z limitem).
        Zla odpowiedz -> None bez wyjatku (wyjatek resetowalby logowanie).
        """

        def _work(client: Client) -> dict[str, Any] | None:
            _refresh_oauth(client)
            try:
                payload = _gateway_get(client, librus_urls.GATEWAY_API_ATTENDANCE).json()
            except ValueError:
                payload = None
            attendances = payload.get("Attendances") if isinstance(payload, dict) else None
            if attendances is None:
                log = _LOGGER.debug if self._attendance_warned else _LOGGER.warning
                log("Frekwencja: brak pola 'Attendances' w odpowiedzi gateway API")
                self._attendance_warned = True
                return None

            lesson_to_subject_id = _gateway_lookup(
                client, _GATEWAY_LESSONS, "Lessons",
                lambda l: (l.get("Subject") or {}).get("Id"),
            )
            subject_names = _gateway_lookup(
                client, _GATEWAY_SUBJECTS, "Subjects", lambda s: s.get("Name", ""),
            )
            lesson_ids = {(a.get("Lesson") or {}).get("Id") for a in attendances} - {None}
            missing = [i for i in lesson_ids if i not in lesson_to_subject_id]
            if len(missing) > _MAX_LESSON_LOOKUPS:
                _LOGGER.warning(
                    "Frekwencja: %d lekcji bez przedmiotu w hurtowej liście "
                    "(limit %d) — pomijam przeliczenie", len(missing), _MAX_LESSON_LOOKUPS,
                )
                return None
            for lesson_id in missing:
                try:
                    lesson = client.get(f"{_GATEWAY_LESSONS}/{lesson_id}").json()["Lesson"]
                    lesson_to_subject_id[lesson_id] = (lesson.get("Subject") or {}).get("Id")
                except Exception:  # noqa: BLE001 — przedmiot "nieznany"
                    continue
            lesson_subject: dict[Any, str] = {}
            for lesson_id, subject_id in lesson_to_subject_id.items():
                if subject_id is None:
                    continue
                if subject_id not in subject_names:
                    try:
                        subject_names[subject_id] = client.get(
                            f"{_GATEWAY_SUBJECTS}/{subject_id}"
                        ).json()["Subject"]["Name"]
                    except Exception:  # noqa: BLE001
                        continue
                lesson_subject[lesson_id] = subject_names[subject_id]

            if not self._attendance_stats_logged:
                _LOGGER.info(
                    "Frekwencja z gateway API: wpisy=%d lekcje=%d dociągnięte=%d "
                    "bez_przedmiotu=%d",
                    len(attendances), len(lesson_ids), len(missing),
                    len(lesson_ids - set(lesson_subject)),
                )
                self._attendance_stats_logged = True
            return _attendance_stats(attendances, lesson_subject, _current_semester())

        return await self._with_retry("attendance_stats", _work)


    async def async_get_message_content(self, href: str) -> dict[str, str] | None:
        """Pobierz pełną treść wiadomości (inner HTML) po numerycznym ID href.

        UWAGA: GET na URL wiadomości SERVER-SIDE oznacza ją jako przeczytaną
        w Librusie. Drugi rodzic na osobnym koncie Librus nie jest dotknięty.
        Implementacja własna (nie przez message_content() z librus-apix) —
        biblioteka zwraca .text (plain text); potrzebujemy decode_contents() (HTML).
        """
        def _work(client: Client) -> dict[str, str]:
            from bs4 import BeautifulSoup
            from librus_apix.exceptions import ParseError
            from librus_apix.helpers import no_access_check
            from librus_apix.messages import unwrap_message_data
            import librus_apix.urls as _urls

            # Krok 1: Odwiedź listę wiadomości — symuluje nawigację użytkownika,
            # prymuje stan sesji Librusa przed fetchem konkretnej wiadomości.
            client.post(_urls.MESSAGE_URL, data={
                "numer_strony105": 0,
                "porcjowanie_pojemnik105": "105",
            })

            # Krok 2: Pobierz konkretną wiadomość (side-effect: SS mark-as-read).
            soup = no_access_check(
                BeautifulSoup(
                    client.get(_urls.MESSAGE_URL + "/" + href).text, "lxml"
                )
            )
            message_data = soup.select_one("table[class='stretch']")
            if message_data is None:
                raise ParseError("Error in parsing message data.")
            trs = message_data.select("tr")
            if len(trs) < 3:
                raise ParseError("Not enough rows in message_data")
            author_row, title_row, date_row = trs[:3]
            content = soup.find("div", attrs={"class": "container-message-content"})
            if content is None:
                raise ParseError("Error in parsing message content.")

            # Librus embeds attachment download URLs in onclick of <img> elements:
            # otworz_w_nowym_oknie("\/wiadomosci\/pobierz_zalacznik\/MSG_ID\/ATTACH_ID", ...)
            attachments: list[dict[str, str]] = []
            seen_urls: set[str] = set()

            for img in soup.select("img[onclick*='pobierz_zalacznik']"):
                onclick = img.get("onclick", "")
                m = re.search(r'"((?:\\/|/)[^"]+pobierz_zalacznik[^"]+)"', onclick)
                if not m:
                    continue
                url = m.group(1).replace("\\/", "/")
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                # Filename is in the sibling <td> (same <tr>, first cell)
                tr = img.find_parent("tr")
                name = ""
                if tr:
                    tds = tr.find_all("td")
                    if tds:
                        name = tds[0].get_text(strip=True)
                attachments.append({"name": name, "url": url})

            return {
                "author": unwrap_message_data(author_row),
                "title": unwrap_message_data(title_row),
                "date": unwrap_message_data(date_row),
                "content": content.decode_contents(),
                "attachments": attachments,
            }

        try:
            return await self._with_retry("message_content", _work)
        except Exception as exc:
            _LOGGER.warning("Could not fetch message content for %s: %s", href, exc)
            return None
        finally:
            self.close_connections()


    async def async_download_attachment(self, attachment_url: str) -> dict[str, Any] | None:
        """Pobierz zalacznik przez sesje Librusa i zwroc jako base64.

        Adres musi byc sciezka `/wiadomosci/pobierz_zalacznik/<id>/<id>`; inny
        konczy sie `None` bez zadnego zapytania. Przekierowania sa sledzone
        recznie i tylko po HTTPS do hostow `*.librus.pl`.
        """
        path = attachment_path(attachment_url)
        if path is None:
            _LOGGER.warning("Refusing to download attachment from unexpected URL")
            return None

        def _work(client: Client) -> dict[str, Any]:
            import base64
            import time as _time
            from urllib.parse import urlparse, parse_qs
            import librus_apix.urls as _urls

            full_url = _urls.BASE_URL + path

            # Przygotuj sesje z odpowiednimi cookies — Client.get() nie obsluguje kwargs
            client.cookies.update(client.token.access_cookies())
            session = client._session
            session.headers = _urls.HEADERS
            session.cookies = client.cookies
            redirects = 0

            def _checked(url: str) -> str:
                """Adres do zapytania: http librus.pl -> https, reszta tylko librus.pl."""
                if url.startswith("http://") and _is_librus_url("https://" + url[7:]):
                    url = "https://" + url[7:]
                if not _is_librus_url(url):
                    raise AttachmentDownloadError("host spoza librus.pl albo zly adres")
                return url

            def _count_redirect() -> None:
                nonlocal redirects
                redirects += 1
                if redirects > _ATTACHMENT_MAX_REDIRECTS:
                    raise AttachmentDownloadError("za duzo przekierowan")

            def _send(method: str, url: str, **kwargs: Any) -> Any:
                return getattr(session, method)(
                    _checked(url), proxies=client.proxy, allow_redirects=False,
                    stream=True, **kwargs,
                )

            def _request(method: str, url: str, **kwargs: Any) -> Any:
                """Zapytanie z recznym sledzeniem przekierowan (wspolny budzet)."""
                while True:
                    response = _send(method, url, **kwargs)
                    location = response.headers.get("Location", "")
                    if response.status_code not in _REDIRECT_CODES or not location:
                        return response
                    _count_redirect()
                    url = urljoin(url, location)
                    if response.status_code not in _KEEP_METHOD_CODES:
                        method, kwargs = "get", {}

            def _is_login(location: str) -> bool:
                low = location.lower()
                return any(h in low for h in _LOGIN_HINTS)

            # Librus zwraca 302 do CSTryToDownload — sprawdzamy go sami.
            response = _send("get", full_url)

            if response.status_code in _REDIRECT_CODES:
                direct = False
                _count_redirect()
                location = urljoin(full_url, response.headers.get("Location", ""))
                if _is_login(location):
                    raise TokenError("Sesja wygasla: przekierowanie na logowanie")
                location = _checked(location)

                if "CSTryToDownload" in location or "singleUseKey" in location:
                    parsed = urlparse(location)
                    key = parse_qs(parsed.query).get("singleUseKey", [None])[0]

                    # Krok 1: GET CSTryToDownload — inicjuje pobieranie po stronie serwera
                    r_try = _request("get", location)

                    if not key:
                        m = re.search(r'singleUseKey\s*=\s*["\']([^"\']+)["\']', r_try.text)
                        key = m.group(1) if m else None

                    if key:
                        # Krok 2: Poll CSCheckKey do "ready" (max 10 prob, 0.5s przerwa)
                        check_url = "https://sandbox.librus.pl/index.php?action=CSCheckKey"
                        for _ in range(10):
                            r_check = _request("post", check_url, data={"singleUseKey": key})
                            try:
                                if r_check.json().get("status") == "ready":
                                    break
                            except Exception:
                                pass
                            _time.sleep(0.5)

                        # Krok 3: GET CSDownload
                        download_url = location.replace("CSTryToDownload", "CSDownload")
                        response = _request("get", download_url)
                    else:
                        response = r_try

                elif "GetFile" in location:
                    response = _request("get", location.rstrip("/") + "/get")
                else:
                    response = _request("get", location)
            else:
                direct = True

            body, content_type = _read_attachment_body(response)
            if (
                content_type.lower() == "text/html"
                and body.lstrip()[:15].lower().startswith(_HTML_PREFIXES)
            ):
                if direct:
                    # Synergia oddala strone zamiast pliku: wygasla sesja.
                    raise TokenError("Sesja wygasla: HTML zamiast zalacznika")
                raise AttachmentDownloadError("odpowiedz HTML zamiast pliku")

            filename = _attachment_filename(
                response.headers.get("Content-Disposition", ""), path
            )

            _LOGGER.debug("Pobrano zalacznik %s (%s, %d B)", filename, content_type, len(body))

            return {
                "filename": filename,
                "content_type": content_type,
                "data": base64.b64encode(body).decode("utf-8"),
            }

        try:
            return await self._with_retry("attachment", _work)
        except Exception as exc:
            _LOGGER.warning("Could not download attachment %s: %s", path, exc)
            return None
        finally:
            self.close_connections()


async def _async_options_updated(hass: HomeAssistant, entry: LibrusConfigEntry) -> None:
    """Reload the entry whenever the user changes options."""
    await hass.config_entries.async_reload(entry.entry_id)


def _setup_services(hass: HomeAssistant) -> None:
    """Register mark-as-read services (no-op if already registered)."""
    if hass.services.has_service(DOMAIN, SERVICE_DISMISS_MESSAGE_NOTIFICATION):
        return

    _schema_with_href = vol.Schema({
        vol.Required("entry"): cv.string,
        vol.Required("message_href"): cv.string,
    })
    _schema_entry_only = vol.Schema({
        vol.Required("entry"): cv.string,
    })

    def _resolve_coordinator(entry_id: str) -> LibrusDataUpdateCoordinator:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_entry",
                translation_placeholders={"entry_id": entry_id},
            )
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="entry_not_initialized",
            )
        return runtime.coordinator

    def _validate_href(coordinator: LibrusDataUpdateCoordinator, href: str) -> dict:
        msgs = (coordinator.data or {}).get("messages") or []
        msg = next((m for m in msgs if m.get("href") == href), None)
        if msg is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="message_not_found",
                translation_placeholders={"href": href},
            )
        return msg

    async def _dismiss_notification(call: ServiceCall) -> None:
        import hashlib
        from homeassistant.components import persistent_notification

        entry_id: str = call.data["entry"]
        href: str = call.data["message_href"]
        coordinator = _resolve_coordinator(entry_id)
        _validate_href(coordinator, href)
        await coordinator.read_messages_store.async_mark_read(href)
        for m in (coordinator.data or {}).get("messages", []):
            if m.get("href") == href:
                m["notification_dismissed"] = True
                break
        coordinator.async_set_updated_data(coordinator.data)
        href_hash = hashlib.sha1(href.encode()).hexdigest()[:10]
        notification_id = f"librus_apix_msg_{entry_id}_{href_hash}"
        persistent_notification.async_dismiss(hass, notification_id)

    async def _restore_notification(call: ServiceCall) -> None:
        entry_id: str = call.data["entry"]
        href: str = call.data["message_href"]
        coordinator = _resolve_coordinator(entry_id)
        _validate_href(coordinator, href)
        await coordinator.read_messages_store.async_mark_unread(href)
        for m in (coordinator.data or {}).get("messages", []):
            if m.get("href") == href:
                m["notification_dismissed"] = False
                break
        coordinator.async_set_updated_data(coordinator.data)

    async def _clear_dismissed(call: ServiceCall) -> None:
        entry_id: str = call.data["entry"]
        coordinator = _resolve_coordinator(entry_id)
        await coordinator.read_messages_store.async_clear()
        for m in (coordinator.data or {}).get("messages", []):
            m["notification_dismissed"] = False
        coordinator.async_set_updated_data(coordinator.data)

    async def _fetch_content(call: ServiceCall) -> dict:
        entry_id: str = call.data["entry"]
        href: str = call.data["message_href"]
        coordinator = _resolve_coordinator(entry_id)
        _validate_href(coordinator, href)
        content = await coordinator.client.async_get_message_content(href)
        if content is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="message_fetch_failed",
                translation_placeholders={"href": href},
            )
        await coordinator.read_messages_store.async_mark_read(href)
        for m in (coordinator.data or {}).get("messages", []):
            if m.get("href") == href:
                m["notification_dismissed"] = True
                break
        coordinator.async_set_updated_data(coordinator.data)
        # Ensure attachments key is always present (backwards-compat with older clients)
        content.setdefault("attachments", [])
        return content

    hass.services.async_register(
        DOMAIN, SERVICE_DISMISS_MESSAGE_NOTIFICATION, _dismiss_notification,
        schema=_schema_with_href,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_RESTORE_MESSAGE_NOTIFICATION, _restore_notification,
        schema=_schema_with_href,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_CLEAR_DISMISSED_NOTIFICATIONS, _clear_dismissed,
        schema=_schema_entry_only,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_FETCH_MESSAGE_CONTENT, _fetch_content,
        schema=_schema_with_href,
        supports_response=SupportsResponse.ONLY,
    )

    async def _list_messages(call: ServiceCall) -> dict:
        entry_id: str = call.data["entry"]
        offset: int = call.data["offset"]
        count: int = call.data["count"]
        coordinator = _resolve_coordinator(entry_id)
        # Read from coordinator cache — NO Librus API call.
        # coordinator.data["messages"] is already annotated by _annotate_messages.
        all_messages: list = (coordinator.data or {}).get("messages", [])
        page = all_messages[offset : offset + count]
        return {
            "messages": [
                {
                    "sender": m["author"],
                    "title": m["title"],
                    "date": m["date"],
                    "unread": m.get("unread", False),
                    "is_recent": _is_recent(m.get("date", "")),
                    "notification_dismissed": m.get("notification_dismissed", False),
                    "has_attachment": m.get("has_attachment", False),
                    "href": m.get("href", ""),
                }
                for m in page
            ],
            "has_more": len(all_messages) > offset + count,
            "total_count": len(all_messages),
        }

    hass.services.async_register(
        DOMAIN, SERVICE_LIST_MESSAGES, _list_messages,
        schema=vol.Schema({
            vol.Required("entry"): cv.string,
            vol.Optional("offset", default=0): vol.All(int, vol.Range(min=0)),
            vol.Optional("count", default=10): vol.All(int, vol.Range(min=1, max=100)),
        }),
        supports_response=SupportsResponse.ONLY,
    )

    async def _download_attachment(call: ServiceCall) -> dict:
        entry_id: str = call.data["entry"]
        attachment_url: str = call.data["attachment_url"]
        coordinator = _resolve_coordinator(entry_id)
        if attachment_path(attachment_url) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_attachment_url",
            )
        result = await coordinator.client.async_download_attachment(attachment_url)
        if result is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="attachment_download_failed",
                translation_placeholders={"url": attachment_url},
            )
        return result

    hass.services.async_register(
        DOMAIN, SERVICE_DOWNLOAD_ATTACHMENT, _download_attachment,
        schema=vol.Schema({
            vol.Required("entry"): cv.string,
            vol.Required("attachment_url"): cv.string,
        }),
        supports_response=SupportsResponse.ONLY,
    )


async def async_setup_entry(hass: HomeAssistant, entry: LibrusConfigEntry) -> bool:
    """Set up Librus APIX from a config entry."""
    # Seed RNG by entry_id so each child gets a stable but distinct UA
    # across HA restarts (deterministic per entry, different per entry).
    rng = random.Random(entry.entry_id)
    humanize = entry.options.get(OPT_HUMANIZE, DEFAULT_HUMANIZE)
    client = LibrusApiClient(
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        rng=rng,
        humanize=humanize,
        # Backoff logowania musi przezyc ponowne tworzenie klienta przy retry setupu.
        auth_state=hass.data.setdefault(DOMAIN, {}).setdefault(
            entry.entry_id, AuthState()
        ),
    )

    # Coordinator wykonuje pierwszy login w _async_setup() podczas
    # async_config_entry_first_refresh(). On failure rzuca ConfigEntryNotReady
    # (np. Librus maintenance) — HA retryuje setup z exponential backoff.
    # Osobny RNG dla koordynatora (kolejność/pauzy) — niezależny od UA-RNG
    # by każdy refresh dawał inną kolejność, niezależnie od UA wybranego raz.
    coord_rng = random.Random(f"{entry.entry_id}-coordinator")
    coordinator = LibrusDataUpdateCoordinator(
        hass, client, config_entry=entry, rng=coord_rng
    )

    read_store = ReadMessagesStore(hass, entry.entry_id)
    await read_store.async_load()
    coordinator.read_messages_store = read_store

    try:
        integration = await async_get_integration(hass, DOMAIN)
        integration_version = str(integration.version)
    except Exception:  # noqa: BLE001 — wersja tylko do wykrycia aktualizacji
        integration_version = ""
    data_store = LibrusDataStore(hass, entry.entry_id, integration_version)
    coordinator.data_store = data_store
    cached = await data_store.async_load()

    if cached is not None:
        saved_at = cached.saved_at
        coordinator.restore_from_cache(cached)
        _LOGGER.debug(
            "Loaded coordinator data from cache (saved %s), skipping first_refresh",
            saved_at.isoformat(),
        )
        # Jeśli cache jest starszy niż jeden interwał — odśwież szybko po 60s,
        # by nie pokazywać nieaktualnych danych dłużej niż jeden cykl.
        base_min = entry.options.get(OPT_BASE_MINUTES, DEFAULT_BASE_MINUTES)
        cache_age = dt_util.utcnow() - saved_at
        if cached.version_changed or cache_age.total_seconds() > base_min * 60:
            # Po aktualizacji integracji dane odswiezamy od razu — cache moze
            # miec stary ksztalt, a pierwsze pobranie dziedzin tylko je zapamieta.
            _LOGGER.debug(
                "Cache stale or integration updated (age=%s), refresh in 60s", cache_age
            )
            coordinator._unsub_next = async_call_later(
                hass, 60, coordinator._scheduled_refresh
            )
        else:
            coordinator.schedule_next_refresh()
    else:
        await coordinator.async_config_entry_first_refresh()
        # Custom scheduler kicks off here so coordinator.data["schedule"] is
        # already populated from the first refresh — schedule_next_refresh
        # reads is_school_day(today, schedule) to slow down on holidays.
        coordinator.schedule_next_refresh()

    # Oba warianty startu (cache i pierwszy refresh) maja ten sam tick polnocy.
    entry.async_on_unload(
        async_track_time_change(
            hass, coordinator.midnight_tick, hour=0, minute=0, second=5
        )
    )

    entry.runtime_data = LibrusRuntimeData(client=client, coordinator=coordinator)

    _remove_obsolete_entities(hass, entry)
    _setup_services(hass)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


# unique_id suffixes of entities dropped in past releases. Stale registry
# entries would otherwise linger forever as "unavailable".
_OBSOLETE_ENTITY_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("sensor", "zapowiedzi"),  # v4.0: replaced by sensor.terminarz
)


def _remove_obsolete_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove registry entries of entities no longer provided by the integration."""
    registry = er.async_get(hass)
    for platform, suffix in _OBSOLETE_ENTITY_SUFFIXES:
        entity_id = registry.async_get_entity_id(
            platform, DOMAIN, f"{entry.entry_id}_{suffix}"
        )
        if entity_id is not None:
            _LOGGER.info("Removing obsolete entity %s", entity_id)
            registry.async_remove(entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: LibrusConfigEntry) -> bool:
    """Unload a config entry. runtime_data is cleaned up by HA automatically."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        entry.runtime_data.client.close_connections()
    return unload_ok