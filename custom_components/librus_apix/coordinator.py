"""DataUpdateCoordinator for the Librus APIX integration."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

import hashlib
import re

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_BASE_MINUTES,
    DEFAULT_HUMANIZE,
    DEFAULT_JITTER,
    DEFAULT_MESSAGE_NOTIFY,
    DEFAULT_OFF_SCHOOL_MULTIPLIER,
    DEFAULT_QUIET_END,
    DEFAULT_QUIET_HOURS_ENABLED,
    DEFAULT_QUIET_START,
    DOMAIN,
    EVENT_NOWA_WIADOMOSC,
    OPT_BASE_MINUTES,
    OPT_HUMANIZE,
    OPT_JITTER,
    OPT_MESSAGE_NOTIFY,
    OPT_OFF_SCHOOL_MULTIPLIER,
    OPT_QUIET_END,
    OPT_QUIET_HOURS_ENABLED,
    OPT_QUIET_START,
    SCAN_INTERVAL,
)
from .grade_corrections import link_grade_corrections
from .homework_merge import GATEWAY_BLOCKED, merge_homework
from .lesson_tags import TAG_KINDS, lesson_tag
from .time_utils import days_until, is_recent, schedule_months_ahead, today as _today
from .humanize import (
    is_school_day,
    jitter_pause_seconds,
    next_run_delay,
    next_school_start,
    random_endpoint_order,
)

if TYPE_CHECKING:
    from . import LibrusApiClient
    from ._data_store import LibrusDataStore
    from ._message_store import ReadMessagesStore

_LOGGER = logging.getLogger(__name__)

# Defaults for the human-like scheduler. PR 6 makes them user-tunable
# via OptionsFlow; for now they're hard-coded constants.
_DEFAULT_BASE_MINUTES = 120.0
_DEFAULT_JITTER = 0.25
# Off-school multiplier — extends the base interval on weekends, holidays,
# breaks, and any other day Librus marks as a day off in the schedule.
# 6 × 120 min = 12 h; in practice a refresh per breakfast and per dinner.
_DEFAULT_OFF_SCHOOL_MULTIPLIER = 6.0
# Sentinel update_interval — DataUpdateCoordinator requires one but we drive
# refreshes ourselves via async_call_later. Picked far enough in the future
# that the built-in poll never fires before our scheduler does.
_SENTINEL_UPDATE_INTERVAL = timedelta(days=1)

# Number of consecutive refreshes returning None for *every* endpoint before
# we surface a repair issue. 5 ticks at 30 minute SCAN_INTERVAL ≈ 2.5 h —
# enough to filter transient outages without making the user wait too long.
_LIB_OUTDATED_THRESHOLD = 5

# Repair issue identifiers (Gold rule `repair-issues`). Stable across refreshes
# so HA can deduplicate and let the user dismiss them.
ISSUE_LIB_OUTDATED = "librus_lib_outdated"
# Wlasny parser planu/terminarza zawodzi, dziala awaryjnie biblioteka.
ISSUE_PARSER_FALLBACK = "librus_parser_fallback"
_PARSER_FALLBACK_THRESHOLD = 3
ISSUE_AUTH_FAILED = "auth_failed"

# Limit kolejki zdarzen jednego klucza na cykl (np. pierwszy cykl po dlugiej
# przerwie); starsze ponad limit sa odrzucane z ostrzezeniem.
_MAX_PENDING_EVENTS = 10

# Event entity keys (v3.0). Replace the legacy `hass.bus.fire` mechanism —
# the coordinator now buffers payloads and event entities consume them via
# `consume_pending_events(key)` in their listener.
EVENT_KEY_NEW_MESSAGE = "new_message"
EVENT_KEY_NEW_GRADE = "new_grade"
EVENT_KEY_NEW_EXAM = "new_exam"
EVENT_KEY_NEW_ANNOUNCEMENT = "new_announcement"
EVENT_KEY_NEW_ABSENCE = "new_absence"
EVENT_KEY_NEW_HOMEWORK = "new_homework"
EVENT_KEY_NEW_SCHEDULE_EVENT = "new_schedule_event"
EVENT_KEY_NEW_NOTE = "new_note"
EVENT_KEY_NEW_BEHAVIOR_ENTRY = "new_behavior_entry"
EVENT_KEY_NEW_TIMETABLE_CHANGE = "new_timetable_change"
EVENT_KEYS = (
    EVENT_KEY_NEW_MESSAGE,
    EVENT_KEY_NEW_GRADE,
    EVENT_KEY_NEW_EXAM,
    EVENT_KEY_NEW_ANNOUNCEMENT,
    EVENT_KEY_NEW_ABSENCE,
    EVENT_KEY_NEW_HOMEWORK,
    EVENT_KEY_NEW_SCHEDULE_EVENT,
    EVENT_KEY_NEW_NOTE,
    EVENT_KEY_NEW_BEHAVIOR_ENTRY,
    EVENT_KEY_NEW_TIMETABLE_CHANGE,
)


# Dziedziny zdarzen (klucze `coordinator.data`), kazda z wlasnym seen-setem
# i wlasnym stanem "zapamietana" w `_seeded`.
SEED_DOMAINS = (
    "messages", "grades", "upcoming_exams", "schedule", "announcements",
    "attendance", "homework", "notes", "behavior", "timetable",
)


# Wylacznik kanalu gateway (`HomeWorkAssignments`): False = tylko lista HTML,
# bez zapytan o tresc zadan.
_HOMEWORK_GATEWAY_ENABLED = True
_HOMEWORK_DAYS_AHEAD = 30
# Pseudo-dziedzina w `_seeded` (trwale w cache): gateway odpowiedzial juz raz i
# jego pozycje tylko-z-gateway zostaly zapamietane (pierwsza taka odpowiedz tylko
# seeduje te pozycje, bez zdarzen).
_HOMEWORK_GATEWAY_SEEDED = "homework_gateway"


def _homework_key(hw: dict) -> tuple:
    """Identity of a homework item for new-item detection.

    Znormalizowane id zadania (z HTML `href` albo gateway `Id`), bo zmiana
    tematu nie moze dawac "nowego" zadania; bez id — krotka pol (stary ksztalt).
    """
    if hw.get("id"):
        return ("id", hw["id"])
    return (
        hw.get("subject", ""), hw.get("due_date_raw", ""),
        hw.get("category", ""), hw.get("topic", ""),
    )


# Payload `new_schedule_event`: pelny Opis (wieloliniowy) potrafi miec kilka
# tysiecy znakow, a atrybuty encji zdarzenia trafiaja do recordera.
_EVENT_DESCRIPTION_MAX = 500


def _short_description(text: str) -> str:
    text = text or ""
    if len(text) <= _EVENT_DESCRIPTION_MAX:
        return text
    return text[: _EVENT_DESCRIPTION_MAX - 1] + "…"


# Symbole frekwencji, ktore daja zdarzenie `new_absence`: nieobecnosc
# (nb/u), spoznienie (sp) i zwolnienie (zw).
_TRACKED_ATTENDANCE = ("is_absence", "is_late", "is_release")
_MAX_ABSENCE_SYMBOLS = 1000


def _absence_key(att: dict) -> str:
    """Identity of an attendance entry: Librus link, else (date, lesson, subject).

    Symbol nie nalezy do klucza — usprawiedliwienie (`nb` -> `u`) to ten sam
    wpis w nowym stanie, a nie nowy wpis.
    """
    if href := att.get("href"):
        return href
    return f"{att.get('date', '')}|{att.get('period')}|{att.get('subject', '')}"


def _is_tracked_attendance(att: dict) -> bool:
    return any(att.get(flag) for flag in _TRACKED_ATTENDANCE)


def _grade_keys(grades: list[dict]) -> list[tuple]:
    """Klucze ocen rownolegle do listy: (przedmiot, data, ocena, kategoria, n).

    `n` to numer wystapienia identycznej czworki, wiec dwie takie same oceny
    tego dnia (np. dwa "+") to dwa wpisy. Zmiana kategorii istniejacej oceny
    daje nowy klucz — swiadomie akceptowane.
    """
    counts: dict[tuple, int] = {}
    keys = []
    for grade in grades:
        base = (
            grade["subject"], grade["date"], grade["grade"],
            grade.get("category", ""),
        )
        n = counts.get(base, 0)
        counts[base] = n + 1
        keys.append((*base, n))
    return keys


def _schedule_key(ev: dict) -> tuple:
    """Identity of a schedule entry: (Librus link, date) when present, else content.

    Link (`href`, e.g. "szczegoly/7623657") nie zmienia sie przy edycji wpisu,
    wiec zmiana tytulu/przedmiotu nie daje falszywego "nowego wpisu"; data jest
    w kluczu, wiec przeniesiony sprawdzian alarmuje ponownie. Wpisy bez linku
    (zastepstwa) dziela sie po (data, przedmiot, tytul). Ten sam klucz ma
    `new_exam`.
    """
    if href := ev.get("href"):
        return ("href", href, ev.get("date", ""))
    return ("content", ev.get("date", ""), ev.get("subject", ""), ev.get("title", ""))


# Oceny z zachowania, ktorych zmiana wysyla new_behavior_entry.
_BEHAVIOR_GRADE_FIELDS = ("predicted_sem1", "grade_sem1", "predicted_year", "grade_year")


def _behavior_entry_key(entry: dict) -> tuple:
    """Identity of a behaviour points entry (Librus gives no id)."""
    return (
        "entry", entry.get("date", ""), entry.get("category", ""),
        entry.get("points"), entry.get("semester"),
    )


def _behavior_grade_key(field: str, grade: str) -> tuple:
    return ("grade", field, grade)


def _behavior_keys(behavior: dict | None) -> list[tuple]:
    behavior = behavior or {}
    keys = [_behavior_entry_key(e) for e in behavior.get("entries") or []]
    keys += [
        _behavior_grade_key(f, behavior[f])
        for f in _BEHAVIOR_GRADE_FIELDS if behavior.get(f)
    ]
    return keys


def _attach_topics(timetable: list[dict], topics: list[dict]) -> list[dict]:
    """Kopie lekcji planu z `topic` ze "Zrealizowanych lekcji" (data, nr)."""
    by_slot = {
        (t.get("date"), t.get("lesson_number")): t.get("topic")
        for t in topics if t.get("topic")
    }
    result = []
    for period in timetable:
        period = {k: v for k, v in period.items() if k != "topic"}
        if topic := by_slot.get((period.get("date"), period.get("lesson_number"))):
            period["topic"] = topic
        result.append(period)
    return result


def _mark_days_off(
    timetable: list[dict],
    schedule: list[dict],
    past_days_off: frozenset[str] | set[str] = frozenset(),
) -> list[dict]:
    """Kopie lekcji planu z `day_off` (True/False) wg dni wolnych z terminarza.

    Dzien wolny ucznia to wpis terminarza z `is_day_off`; nieobecnosc
    nauczyciela (`teacher_absence`) nim nie jest. Flage ustawiamy na kazdej
    lekcji (takze False), zeby stara wartosc z cache nie przezyla usunietego
    dnia wolnego. Fetcher terminarza pomija przeszle wpisy, wiec dni wolne
    minionych dni (np. poniedzialek biezacego tygodnia) przekazuje wolajacy
    jako `past_days_off` (z poprzedniego planu).
    """
    days_off = set(past_days_off) | {
        ev.get("date")
        for ev in schedule or []
        if ev.get("is_day_off") and ev.get("event_type") != "teacher_absence"
    }
    return [
        {**period, "day_off": period.get("date") in days_off}
        for period in timetable
    ]


def _past_days_off(timetable: list[dict] | None) -> set[str]:
    """Daty minionych dni oznaczonych `day_off` w poprzednim planie."""
    today = _today().isoformat()
    return {
        p["date"] for p in timetable or []
        if p.get("day_off") and p.get("date") and p["date"] < today
    }


def _horizon_months() -> set[str]:
    """Miesiace ("YYYY-MM") terminarza w biezacym horyzoncie pobierania."""
    start = _today().replace(day=1)
    months = set()
    for offset in range(schedule_months_ahead()):
        index = start.year * 12 + start.month - 1 + offset
        months.add(f"{index // 12:04d}-{index % 12 + 1:02d}")
    return months


def _timetable_changes(timetable: list[dict] | None) -> dict[tuple, dict]:
    """Zmiany w planie: {klucz: lekcja}, bez powtorzen.

    Klucz (data, numer lekcji, kod tagu) dla zastepstwa/odwolania/przesuniecia,
    a dzien wolny to jeden klucz (data, "day_off") na dzien (nie na lekcje).
    Lekcje o tym samym kluczu (np. grupy) licza sie raz.
    """
    changes: dict[tuple, dict] = {}
    for period in timetable or []:
        tag = lesson_tag(
            period.get("info") or {},
            struck=bool(period.get("struck")),
            day_off=bool(period.get("day_off")),
        )
        if tag is None:
            continue
        code = tag[0]
        if code == "WOLNE":
            key = (period.get("date", ""), "day_off")
        else:
            key = (period.get("date", ""), period.get("lesson_number"), code)
        if key not in changes or (
            code == "WOLNE"
            and (period.get("lesson_number") or 99)
            < (changes[key].get("lesson_number") or 99)
        ):
            changes[key] = period
    return changes


_is_recent = is_recent


_MESSAGE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _merge_messages(
    previous: list[dict[str, Any]], fresh: list[dict[str, Any]] | None
) -> list[dict[str, Any]]:
    """Scal wiadomosci z delta-fetchu z poprzednimi po `href`.

    Swieze wartosci (np. `unread`) wygrywaja; pola tylko lokalne ze starego
    wpisu zostaja; duplikaty swiezych (pierwsze wystapienie) sa usuwane.
    Wpisy z historii, ktorych nie ma w swiezych, a ktore sa NOWSZE od
    najstarszej pobranej wiadomosci (data scisle wieksza), zostaly usuniete
    w Librusie i wypadaja. Kolejnosc: swieze, potem reszta historii.
    """
    unique: dict[Any, dict[str, Any]] = {}
    for m in fresh or []:
        unique.setdefault(m.get("href"), m)
    fresh_list = list(unique.values())
    old_by_href = {m.get("href"): m for m in previous}
    merged = [{**old_by_href.get(m.get("href"), {}), **m} for m in fresh_list]

    dates = [
        str(m.get("date", "")) for m in fresh_list
        if _MESSAGE_DATE_RE.match(str(m.get("date", "")))
    ]
    oldest = min(dates) if dates else None

    def _deleted(m: dict[str, Any]) -> bool:
        date = str(m.get("date", ""))
        return (
            oldest is not None
            and bool(_MESSAGE_DATE_RE.match(date))
            and date > oldest
        )

    return merged + [m for m in previous if m.get("href") not in unique and not _deleted(m)]


def _add_seen(items: dict[Any, None], key: Any) -> None:
    """Dodaj klucz do zbioru "widziane" (dict zachowuje kolejnosc, bez limitu)."""
    items[key] = None


class LibrusDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator fetching student data from Librus."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        client: LibrusApiClient,
        config_entry: ConfigEntry | None = None,
        *,
        rng: random.Random | None = None,
    ) -> None:
        """Initialize the coordinator.

        Args:
            rng: Optional `random.Random` used for endpoint shuffling and
                inter-fetch pause durations. Tests inject `Random(42)`;
                production seeds by `entry_id` upstream so each child has
                a stable but distinct order pattern.
        """
        self.client = client
        self.data_store: LibrusDataStore | None = None
        self.read_messages_store: ReadMessagesStore | None = None
        self._step_timestamps: dict[str, datetime | None] = {k: None for k in (
            "student_info", "grades", "messages", "schedule",
            "timetable", "attendance", "announcements", "homework", "notes",
            "attendance_stats", "lesson_topics",
        )}
        self._last_full_refresh: datetime | None = None
        self._seen_message_hrefs: dict[str, None] = {}
        self._seen_grade_ids: dict[tuple, None] = {}
        self._seen_exam_ids: dict[tuple, None] = {}
        self._seen_announcement_keys: dict[tuple, None] = {}
        self._seen_absence_keys: dict[str, None] = {}
        # Ostatni znany symbol kazdego wpisu frekwencji (klucz z `_absence_key`);
        # trwale w cache, zeby usprawiedliwienie po restarcie nie zginelo.
        self._absence_symbols: dict[str, str] = {}
        self._seen_homework_keys: dict[tuple, None] = {}
        # Klucze pozycji tylko-z-gateway: zostaja w zbiorze widzianych, gdy gateway
        # w danym cyklu nie odpowiedzial (blad, blokada, wylacznik).
        self._seen_homework_gateway_keys: set[tuple] = set()
        # Czy gateway odpowiedzial w biezacym cyklu (ustawia `_fetch_homework`).
        self._homework_gateway_answered = False
        self._seen_schedule_keys: dict[tuple, None] = {}
        self._seen_note_ids: dict[Any, None] = {}
        self._seen_behavior_keys: dict[tuple, None] = {}
        self._seen_timetable_keys: dict[tuple, None] = {}
        # Miesiace terminarza z ostatniego kompletnego cyklu ("YYYY-MM", trwale
        # w cache): wpisy miesiaca, ktory dopiero wszedl w horyzont, istnieja
        # od tygodni, wiec sa tylko seedowane (bez zdarzen).
        self._schedule_months: set[str] = set()
        self._entering_months: set[str] = set()
        # Dziedziny juz raz poprawnie pobrane i zapamietane (trwale w cache);
        # dopiero potem emituja zdarzenia. `_first_run` tylko pomija jitter.
        self._seeded: set[str] = set()
        self._first_run: bool = True
        # Tracks consecutive ticks where every endpoint returned None — used
        # to escalate to a repair issue suggesting a librus-apix upgrade
        # (Librus likely changed HTML/CSS, breaking the parser).
        self._consecutive_total_failures: int = 0
        self._consecutive_parser_fallbacks: int = 0
        # Pending events buffer — coordinator stuffs unconsumed payloads per
        # event key here (list, oldest first); event entities pop them in
        # their listener and call `_trigger_event` for each.
        self._pending_events: dict[str, list[dict[str, Any]]] = {}
        self._rng = rng or random.Random()
        # Custom scheduler state — see _schedule_next_refresh / async_shutdown.
        self._unsub_next: CALLBACK_TYPE | None = None
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=_SENTINEL_UPDATE_INTERVAL,
            # True: encje (m.in. „Ostatnie odświeżenie”) dostają powiadomienie
            # po każdym cyklu, także gdy dane się nie zmieniły. Niezmieniony
            # stan nie tworzy nowego wpisu w historii, więc koszt jest pomijalny.
            always_update=True,
        )

    def _issue_id(self, kind: str) -> str:
        """Per-entry issue id so multiple entries don't collide."""
        entry_suffix = self.config_entry.entry_id if self.config_entry else "global"
        return f"{kind}_{entry_suffix}"

    def _create_issue_lib_outdated(self) -> None:
        """Surface a repair issue suggesting a librus-apix package upgrade."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id(ISSUE_LIB_OUTDATED),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_LIB_OUTDATED,
            translation_placeholders={"username": self.client.username},
            learn_more_url="https://github.com/LukMaverick/LibrusSynergiaHA/issues",
        )

    def _create_issue_parser_fallback(self) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id(ISSUE_PARSER_FALLBACK),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_PARSER_FALLBACK,
            translation_placeholders={"username": self.client.username},
            learn_more_url="https://github.com/LukMaverick/LibrusSynergiaHA/issues",
        )

    def _track_parser_fallback(
        self, fallback: Any, schedule_ok: bool, timetable_ok: bool
    ) -> None:
        """Repair issue po 3 cyklach z rzedu, w ktorych plan/terminarz poszedl przez biblioteke."""
        fallback = fallback if isinstance(fallback, (set, frozenset)) else set()
        if fallback & {"schedule", "timetable"}:
            self._consecutive_parser_fallbacks += 1
            if self._consecutive_parser_fallbacks >= _PARSER_FALLBACK_THRESHOLD:
                self._create_issue_parser_fallback()
        elif schedule_ok and timetable_ok:
            if self._consecutive_parser_fallbacks:
                self._clear_issue(ISSUE_PARSER_FALLBACK)
            self._consecutive_parser_fallbacks = 0

    def _create_issue_auth_failed(self) -> None:
        """Surface a repair issue mirroring the reauth flow for visibility."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id(ISSUE_AUTH_FAILED),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_AUTH_FAILED,
            translation_placeholders={"username": self.client.username},
        )

    def _clear_issue(self, kind: str) -> None:
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(kind))

    def _seed_domain(self, domain: str, data: dict[str, Any]) -> None:
        """Zapamietaj elementy dziedziny `domain` z `data` bez emitowania zdarzen.

        "Widziane" = klucze z ostatnich kompletnych danych dziedziny — zbior
        jest podmieniany w calosci przy kazdym kompletnym cyklu (nowe = obecne
        minus widziane), wiec nie ma limitu, ktory przy >N kluczach robilby
        z kazdego wpisu "nowy". Wyjatek: wiadomosci pobieramy przyrostowo, wiec
        ich href-y tylko przybywaja.
        """
        if domain == "messages":
            for msg in data.get("messages", []) or []:
                _add_seen(self._seen_message_hrefs, msg.get("href", ""))
        elif domain == "grades":
            self._seen_grade_ids = dict.fromkeys(_grade_keys(data.get("grades") or []))
        elif domain == "upcoming_exams":
            self._seen_exam_ids = dict.fromkeys(
                _schedule_key(e) for e in data.get("upcoming_exams") or []
            )
        elif domain == "announcements":
            self._seen_announcement_keys = dict.fromkeys(
                (a.get("date", ""), a.get("title", ""))
                for a in data.get("announcements") or []
            )
        elif domain == "attendance":
            tracked = [a for a in data.get("attendance") or [] if _is_tracked_attendance(a)]
            self._seen_absence_keys = dict.fromkeys(_absence_key(a) for a in tracked)
            for att in tracked:
                self._set_absence_symbol(_absence_key(att), att.get("symbol", ""))
        elif domain == "homework":
            items = data.get("homework") or []
            gateway_keys = {_homework_key(h) for h in items if h.get("gateway_only")}
            if self._homework_gateway_answered:
                self._seen_homework_gateway_keys = gateway_keys
            else:
                self._seen_homework_gateway_keys |= gateway_keys
            self._seen_homework_keys = dict.fromkeys(
                [*(_homework_key(h) for h in items), *self._seen_homework_gateway_keys]
            )
        elif domain == "schedule":
            self._seen_schedule_keys = dict.fromkeys(
                _schedule_key(e) for e in data.get("schedule") or []
            )
        elif domain == "notes":
            self._seen_note_ids = dict.fromkeys(
                n.get("id") for n in data.get("notes") or []
            )
        elif domain == "behavior":
            self._seen_behavior_keys = dict.fromkeys(_behavior_keys(data.get("behavior")))
        elif domain == "timetable":
            self._seen_timetable_keys = dict.fromkeys(
                _timetable_changes(data.get("timetable"))
            )

    def restore_from_cache(self, cached: Any) -> None:
        """Start z cache (`LibrusCache`): dane, seen-sety i stan zapamietanych dziedzin."""
        self.data = cached.data
        self._seed_seen_sets_from_data(cached.data)
        self._seeded = set(cached.seeded)
        # Zapamietane symbole frekwencji maja pierwszenstwo przed tymi z danych.
        self._absence_symbols.update(cached.absence_symbols)
        self._schedule_months = set(cached.schedule_months)
        self._first_run = False

    def _seed_seen_sets_from_data(self, data: dict[str, Any]) -> None:
        """Seed seen-sets z danych (np. cache po starcie) bez zdarzen.

        Nie zmienia `_seeded` — to jest osobny, trwaly stan "dziedzina byla
        juz raz poprawnie pobrana", wczytywany razem z cache.
        """
        for domain in SEED_DOMAINS:
            self._seed_domain(domain, data)

    # ---------- Options helpers (PR 6) ----------

    def _opts(self) -> dict[str, Any]:
        """Return current entry.options dict (empty when no entry attached)."""
        if self.config_entry is None:
            return {}
        return dict(self.config_entry.options)

    def _opt_humanize(self) -> bool:
        return self._opts().get(OPT_HUMANIZE, DEFAULT_HUMANIZE)

    def _opt_quiet_hours(self) -> tuple[time, time] | None:
        opts = self._opts()
        if not opts.get(OPT_QUIET_HOURS_ENABLED, DEFAULT_QUIET_HOURS_ENABLED):
            return None
        try:
            start = time.fromisoformat(
                opts.get(OPT_QUIET_START, DEFAULT_QUIET_START)
            )
            end = time.fromisoformat(opts.get(OPT_QUIET_END, DEFAULT_QUIET_END))
        except ValueError:
            _LOGGER.warning(
                "Invalid quiet_hours config — falling back to defaults"
            )
            start = time.fromisoformat(DEFAULT_QUIET_START)
            end = time.fromisoformat(DEFAULT_QUIET_END)
        return (start, end)

    @callback
    def schedule_next_refresh(self) -> None:
        """Schedule the next refresh through async_call_later.

        We bypass DataUpdateCoordinator's built-in periodic poll (sentinel
        update_interval=1 day) and drive refreshes ourselves so each tick
        can pick a randomised delay around `_DEFAULT_BASE_MINUTES`.
        """
        if self._unsub_next is not None:
            self._unsub_next()
            self._unsub_next = None

        now = dt_util.now()
        opts = self._opts()
        humanize = self._opt_humanize()
        if humanize:
            schedule = (self.data or {}).get("schedule") or []
            school_day_now = is_school_day(now.date(), schedule)
            quiet = self._opt_quiet_hours()
            multiplier = opts.get(
                OPT_OFF_SCHOOL_MULTIPLIER, DEFAULT_OFF_SCHOOL_MULTIPLIER
            )
            jitter = opts.get(OPT_JITTER, DEFAULT_JITTER)
            school_start = (
                None if school_day_now else next_school_start(now, schedule)
            )
        else:
            # Legacy mode — fixed cadence, no jitter, no quiet hours, no
            # off-school slowdown. Useful for debugging or when the user
            # explicitly wants predictable behaviour.
            school_day_now = True
            quiet = None
            multiplier = 1.0
            jitter = 0.0
            school_start = None

        base = opts.get(OPT_BASE_MINUTES, DEFAULT_BASE_MINUTES)
        delay = next_run_delay(
            self._rng,
            base_minutes=float(base),
            jitter=jitter,
            quiet_hours=quiet,
            is_school_day_now=school_day_now,
            off_school_multiplier=multiplier,
            now=now,
            next_school_start=school_start,
        )
        # Po pierwszym odrzuceniu hasla nastepna proba w oknie backoffu, nie
        # za pelny interwal — prawdziwie zmienione haslo nie czeka godzinami.
        retry = self.client.credential_retry_delay()
        if isinstance(retry, (int, float)) and not isinstance(retry, bool):
            delay = float(retry)
        _LOGGER.debug(
            "Next Librus refresh in %.1f s (humanize=%s, school_day=%s)",
            delay, humanize, school_day_now,
        )
        self._unsub_next = async_call_later(
            self.hass, delay, self._scheduled_refresh
        )

    @callback
    def midnight_tick(self, _now: datetime) -> None:
        """Polnoc w strefie HA: encje przeliczaja "dzis" z danych, bez pobierania.

        `days_until`, liczniki "za N dni" i filtry minionych wpisow sa liczone
        przy odczycie, wiec wystarczy powiadomic encje.
        """
        self.async_update_listeners()

    async def _scheduled_refresh(self, _now) -> None:
        """Async callback fired by async_call_later — refresh + reschedule."""
        self._unsub_next = None
        await self.async_refresh()
        if not self.hass.is_stopping:
            self.schedule_next_refresh()

    async def async_shutdown(self) -> None:
        """Cancel any pending scheduled refresh on entry unload / HA stop."""
        if self._unsub_next is not None:
            self._unsub_next()
            self._unsub_next = None
        await super().async_shutdown()

    async def _async_setup(self) -> None:
        """One-time initialization: first login.

        Called by HA on the first refresh. If Librus is in maintenance,
        ConfigEntryNotReady triggers HA's exponential-backoff retry.
        """
        from . import LibrusAuthError, LibrusMaintenanceError, LibrusTransientError

        try:
            await self.client.async_authenticate()
        except LibrusMaintenanceError as err:
            raise ConfigEntryNotReady(
                f"Librus is in maintenance mode for {self.client.username}. "
                "HA will retry automatically."
            ) from err
        except LibrusTransientError as err:
            # Setup bez cache: nie mamy z czego pokazac danych, wiec ponawiamy.
            raise ConfigEntryNotReady(
                f"Failed to log in to Librus for {self.client.username} "
                f"({err}). HA will retry automatically."
            ) from err
        except LibrusAuthError as err:
            self._create_issue_auth_failed()
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
            ) from err

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch fresh data from the Librus API."""
        from . import (  # local import to avoid circular at module import
            LibrusAuthError,
            LibrusMaintenanceError,
            _current_semester,
            _merge_point_grades,
        )

        # Regula miesiecy; po pobraniu ocen zastepuje ja semestr ustalony z danych.
        current_semester = _current_semester()

        try:
            # Endpoint fetchers, addressed by name. Order is shuffled below
            # per-refresh so the traffic pattern doesn't betray a robot.
            fetchers: dict[str, Callable[[], Awaitable[Any]]] = {
                "student_info": self.client.async_get_student_information,
                "grades": self.client.async_get_grades,
                "messages": lambda: self.client.async_get_messages(
                    known_hrefs=frozenset(
                        m.get("href")
                        for m in (self.data or {}).get("messages", [])
                        if m.get("href")
                    ),
                    unread_hrefs=frozenset(
                        m.get("href")
                        for m in (self.data or {}).get("messages", [])
                        if m.get("href") and m.get("unread")
                    ),
                ),
                # Fetch the full schedule once: sensor.zapowiedzi uses only
                # exam events, calendar.terminarz uses everything.
                "schedule": lambda: self.client.async_get_schedule_events(
                    months_ahead=schedule_months_ahead(),
                    only_exams=False,
                    previous=(self.data or {}).get("schedule"),
                ),
                "timetable": lambda: self.client.async_get_timetable_events(
                    weeks_ahead=4,
                    previous=(self.data or {}).get("timetable"),
                ),
                "attendance": self.client.async_get_attendance,
                "announcements": self.client.async_get_announcements,
                "homework": self._fetch_homework,
                "notes": self.client.async_get_notes,
                "attendance_stats": self.client.async_get_attendance_stats,
                "lesson_topics": self.client.async_get_completed_lessons,
            }
            humanize = self._opt_humanize()
            # Cykl zaczyna sie od informacji o uczniu (jak wejscie na strone po
            # zalogowaniu) — to tez walidacja sesji; reszta w losowej kolejnosci.
            rest = [name for name in fetchers if name != "student_info"]
            order = ["student_info"] + (
                random_endpoint_order(self._rng, rest) if humanize else rest
            )
            _LOGGER.debug(
                "Refresh fetch order (humanize=%s): %s", humanize, order
            )
            results: dict[str, Any] = {}
            for i, name in enumerate(order):
                results[name] = await fetchers[name]()
                if results[name] is not None:
                    self._step_timestamps[name] = dt_util.utcnow()
                # Skip jitter on first_run: HA cancels setup after ~60s,
                # and 11 fetchers × up to 15s pause would exceed that limit.
                if humanize and i < len(order) - 1 and not self._first_run:
                    pause = jitter_pause_seconds(self._rng)
                    _LOGGER.debug(
                        "Pause %.2fs before next fetch after %s", pause, name
                    )
                    await asyncio.sleep(pause)

            student_info = results["student_info"]
            grades = results["grades"]
            # Zachowanie z HTML tej samej strony ocen — odbierane od razu po
            # petli, bo kolejnosc fetcherow jest losowa. None = cache.
            behavior = await self.client.async_get_behavior()
            behavior_data = (
                behavior if behavior is not None
                else (self.data or {}).get("behavior", {})
            )
            # Srednie Librusa z tego samego pobrania — jak zachowanie.
            librus_averages = await self.client.async_get_librus_averages()
            librus_averages_data = (
                librus_averages if librus_averages is not None
                else (self.data or {}).get("librus_averages", {})
            )
            messages = results["messages"]
            schedule_all = results["schedule"]
            # `schedule` zawiera tez minione dni biezacego miesiaca; sprawdziany
            # dla next_exam/new_exam sa tylko od dzis (sensory dodatkowo
            # odsiewaja je o polnocy, bez pobrania).
            today_iso = _today().isoformat()
            upcoming_exams = (
                [
                    e for e in schedule_all
                    if e.get("is_exam") and e.get("date", "") >= today_iso
                ]
                if schedule_all is not None
                else None
            )
            timetable = results["timetable"]
            attendance = results["attendance"]
            announcements = results["announcements"]
            # Homework keeps the cached list on failure in every path (not
            # only when grades fail) — a transient ParseError must not blank
            # the sensor and the calendar.
            homework = results["homework"]
            homework_list = (
                homework if homework is not None
                else (self.data or {}).get("homework", [])
            )
            # Frekwencja z gateway API — przy bledzie zostaja wartosci z cache.
            stats = results["attendance_stats"]
            prev_data = self.data or {}
            attendance_frequency = (
                stats["overall"] if stats is not None
                else prev_data.get("attendance_frequency", {})
            )
            attendance_by_subject = (
                stats["by_subject"] if stats is not None
                else prev_data.get("attendance_by_subject", {})
            )
            # Tematy lekcji: przy bledzie zostaje lista z cache.
            topics = results["lesson_topics"]
            topics_list = (
                topics if topics is not None
                else (self.data or {}).get("lesson_topics", [])
            )
            # Uwagi: jak zadania — przy bledzie zostaje lista z cache.
            notes = results["notes"]
            notes_list = (
                notes if notes is not None
                else (self.data or {}).get("notes", [])
            )

            # Detect "every endpoint failed" (None) — indicates a likely
            # parser breakage in librus-apix. Threshold guards against a
            # single transient outage triggering a repair notification.
            all_none = all(
                v is None
                for v in (
                    student_info, grades, messages, schedule_all, timetable,
                    attendance, announcements, homework, notes, stats, topics,
                )
            )
            # Cykl, w ktorym fetchery pominieto przez logowanie/przerwe, nie mowi
            # nic o parserze — nie liczymy go (ani nie zerujemy licznika).
            login_skipped = self.client.take_login_skipped() is True
            if all_none:
                if not login_skipped:
                    self._consecutive_total_failures += 1
                    if self._consecutive_total_failures >= _LIB_OUTDATED_THRESHOLD:
                        self._create_issue_lib_outdated()
            else:
                if self._consecutive_total_failures > 0:
                    self._clear_issue(ISSUE_LIB_OUTDATED)
                self._consecutive_total_failures = 0

            # Dziedziny z udanym pobraniem (None = awaria, dane z cache). Pierwsze
            # udane pobranie dziedziny tylko ja zapamietuje (patrz _enqueue_events).
            # Czesciowe pobranie (brak miesiaca/tygodnia) nie liczy sie jako
            # udane w tym cyklu — nie wolno seedowac z niepelnych danych.
            partial = self.client.take_partial()
            partial = partial if isinstance(partial, (set, frozenset)) else set()
            self._track_parser_fallback(
                self.client.take_fallback(),
                schedule_all is not None, timetable is not None,
            )
            decided_semester = getattr(self.client, "grades_semester", None)
            if decided_semester in (1, 2):
                current_semester = decided_semester
            if grades is not None and "grades" in partial:
                # Sekcja punktowa sie nie sparsowala: zostaja punktowe oceny z
                # poprzedniego cyklu, zeby nie znikaly i nie wracaly jako nowe.
                prev_points = [
                    g for g in (self.data or {}).get("grades") or []
                    if g.get("type") == "points"
                ]
                grades = _merge_point_grades(grades, prev_points, current_semester)
            fetched_ok = {
                domain for domain, ok in (
                    ("messages", messages is not None),
                    ("grades", grades is not None and "grades" not in partial),
                    (
                        "upcoming_exams",
                        schedule_all is not None and "schedule" not in partial,
                    ),
                    (
                        "schedule",
                        schedule_all is not None and "schedule" not in partial,
                    ),
                    ("announcements", announcements is not None),
                    ("attendance", attendance is not None),
                    ("homework", homework is not None),
                    ("notes", notes is not None),
                    ("behavior", behavior is not None and grades is not None),
                    # Tylko pelny plan i pelny terminarz (klucze dni wolnych zalezą
                    # od terminarza): brakujacy tydzien albo awaryjny parser nie
                    # moga seedowac ani emitowac.
                    (
                        "timetable",
                        timetable is not None and "timetable" not in partial
                        and schedule_all is not None and "schedule" not in partial,
                    ),
                ) if ok
            }

            if grades is None:
                # Fall back to cached grades if available; refresh other slots
                # if their fetches succeeded.
                prev = self.data or {}
                # `is None`, nie `not`: pusta lista to poprawny cache konta
                # bez modulu ocen.
                if prev.get("grades") is None:
                    raise UpdateFailed("Failed to fetch grades and no cache available")
                _LOGGER.warning(
                    "Failed to fetch grades — using cached values"
                )
                result = {
                    "student_info": student_info or prev.get("student_info"),
                    "grades": prev.get("grades", []),
                    "grades_by_subject": prev.get("grades_by_subject", {}),
                    "messages": self._annotate_messages(
                        _merge_messages(prev.get("messages", []), messages)
                    ),
                    "upcoming_exams": (
                        upcoming_exams
                        if upcoming_exams is not None
                        else prev.get("upcoming_exams", [])
                    ),
                    "schedule": (
                        schedule_all
                        if schedule_all is not None
                        else prev.get("schedule", [])
                    ),
                    "timetable": _mark_days_off(
                        _attach_topics(
                            timetable
                            if timetable is not None
                            else prev.get("timetable", []),
                            topics_list,
                        ),
                        schedule_all
                        if schedule_all is not None
                        else prev.get("schedule", []),
                        _past_days_off(prev.get("timetable")),
                    ),
                    "attendance": (
                        attendance
                        if attendance is not None
                        else prev.get("attendance", [])
                    ),
                    "attendance_frequency": attendance_frequency,
                    "attendance_by_subject": attendance_by_subject,
                    "announcements": (
                        announcements
                        if announcements is not None
                        else prev.get("announcements", [])
                    ),
                    "homework": homework_list,
                    "notes": notes_list,
                    "behavior": behavior_data,
                    "librus_averages": librus_averages_data,
                    "lesson_topics": topics_list,
                    "current_semester": current_semester,
                }
                # Reszta sekcji dziala normalnie: zdarzenia (poza ocenami i
                # zachowaniem), cache i koniec "first run".
                self._finish_cycle(
                    result, fetched_ok - {"grades", "behavior"}, full=False
                )
                return result

            # Group grades by subject and tag fresh ones. Wszystkie nowe
            # pola (value/weight/description/title/counts) propagowane są
            # do per-subject sensorow (PR 3) i kalendarza ocen (PR 5).
            grades_by_subject: dict[str, list[dict]] = {}
            for grade in grades:
                subject = grade["subject"]
                if subject not in grades_by_subject:
                    grades_by_subject[subject] = []
                grades_by_subject[subject].append({
                    "subject": subject,
                    "grade": grade["grade"],
                    "value": grade.get("value"),
                    "percent": grade.get("percent"),
                    "max_points": grade.get("max_points"),
                    "counts": grade.get("counts"),
                    "weight": grade.get("weight"),
                    "date": grade["date"],
                    "category": grade["category"],
                    "description": grade.get("description", ""),
                    "description_text": grade.get("description_text", ""),
                    "title": grade.get("title", ""),
                    "comment": grade.get("comment", ""),
                    "teacher": grade["teacher"],
                    "semester": grade.get("semester"),
                    "type": grade.get("type", "numeric"),
                })
            # Correction links are resolved per subject (a "Poprawa oceny" only
            # ever refers to a grade of the same subject).
            grades_by_subject = {
                subject: link_grade_corrections(subject_grades)
                for subject, subject_grades in grades_by_subject.items()
            }

            # Nieudane pobranie sekcji (None) zostawia jej poprzednie dane;
            # [] to poprawny wynik i je nadpisuje.
            def _keep(new: Any, key: str) -> Any:
                return new if new is not None else prev_data.get(key, [])

            # Delta fetch: messages contains only NEW entries. Merge with
            # previously cached ones (deduplicated by href) so the full inbox
            # history is preserved across syncs.
            annotated_messages = self._annotate_messages(
                _merge_messages((self.data or {}).get("messages", []), messages)
            )
            exams_list = _keep(upcoming_exams, "upcoming_exams")
            schedule_list = _keep(schedule_all, "schedule")
            attendance_list = _keep(attendance, "attendance")
            announcements_list = _keep(announcements, "announcements")

            result = {
                "student_info": (
                    student_info if student_info is not None
                    else prev_data.get("student_info")
                ),
                "grades": grades,
                "grades_by_subject": grades_by_subject,
                "messages": annotated_messages,
                "upcoming_exams": exams_list,
                "schedule": schedule_list,
                "timetable": _mark_days_off(
                    _attach_topics(_keep(timetable, "timetable"), topics_list),
                    schedule_list,
                    _past_days_off(prev_data.get("timetable")),
                ),
                "attendance": attendance_list,
                "attendance_frequency": attendance_frequency,
                "attendance_by_subject": attendance_by_subject,
                "announcements": announcements_list,
                "homework": homework_list,
                "notes": notes_list,
                "behavior": behavior_data,
                "librus_averages": librus_averages_data,
                "lesson_topics": topics_list,
                "current_semester": current_semester,
            }

            self._finish_cycle(result, fetched_ok, full=True)
            return result

        except LibrusMaintenanceError:
            _LOGGER.warning(
                "Librus maintenance detected during refresh — keeping cached data"
            )
            if self.data:
                return self.data
            raise UpdateFailed("Librus maintenance and no cached data")
        except LibrusAuthError as err:
            # Password likely changed in Librus — start reauth flow and
            # surface a repair issue so the user has a visible nudge in
            # Settings → Repairs even if they miss the reauth notification.
            self._create_issue_auth_failed()
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
            ) from err
        except UpdateFailed:
            raise
        except Exception as err:
            raise UpdateFailed(f"Librus API error: {err}") from err
        finally:
            # Pule polaczen zyja tylko w obrebie cyklu — po 2 h przerwy
            # i tak bylyby martwe.
            self.client.close_connections()

    def _finish_cycle(
        self, result: dict[str, Any], fetched_ok: set[str], *, full: bool
    ) -> None:
        """Wspolny koniec udanego cyklu: zdarzenia, cache, issue, first_run."""
        self._enqueue_events(result, fetched_ok)
        self._first_run = False

        if self.read_messages_store is not None:
            active_hrefs = {
                m.get("href") for m in result.get("messages", []) if m.get("href")
            }
            self.hass.async_create_task(
                self.read_messages_store.async_purge_stale(active_hrefs)
            )

        # Successful refresh: clear the auth repair issue if present.
        self._clear_issue(ISSUE_AUTH_FAILED)
        saved_at = dt_util.utcnow()
        if full:
            self._last_full_refresh = saved_at
        if self.data_store is not None:
            self.hass.async_create_task(
                self.data_store.async_save(
                    result, saved_at, seeded=self._seeded,
                    absence_symbols=self._absence_symbols,
                    schedule_months=self._schedule_months,
                )
            )

    def _queue_event(self, key: str, payload: dict[str, Any]) -> None:
        """Dolacz payload do kolejki zdarzenia `key` (limit `_MAX_PENDING_EVENTS`)."""
        queue = self._pending_events.setdefault(key, [])
        queue.append(payload)
        if len(queue) > _MAX_PENDING_EVENTS:
            dropped = len(queue) - _MAX_PENDING_EVENTS
            del queue[:dropped]
            _LOGGER.debug(
                "Event queue %s over %d items — dropped %d oldest",
                key, _MAX_PENDING_EVENTS, dropped,
            )

    def consume_pending_events(self, key: str) -> list[dict[str, Any]]:
        """Odbierz i wyczysc kolejke zdarzen `key` (od najstarszego).

        Wolane przez encje `LibrusEvent` w listenerze — kazdy element to jedno
        zdarzenie, wiec kilka nowych elementow w cyklu daje tyle samo zdarzen.
        """
        return self._pending_events.pop(key, [])

    def _enqueue_events(self, data: dict[str, Any], fetched_ok: set[str]) -> None:
        """Buffer payloads for newly observed items so event entities emit them.

        Mark-and-skip via per-domain LRU `_seen_*` sets. Dziedzina emituje
        zdarzenia dopiero po tym, jak raz zostala poprawnie pobrana i
        zapamietana (`_seeded`, trwale w cache) — pierwsze udane pobranie
        dziedziny (takze po nieudanym pierwszym cyklu, po restarcie albo po
        zmianie schematu kluczy) tylko seeduje. Dziedziny spoza `fetched_ok`
        (pobranie nieudane, dane z cache) sa pomijane.
        """
        # Konsumenci (encje zdarzen) odbieraja kolejki synchronicznie po kazdym
        # odswiezeniu; to, co zostalo (wylaczona encja), jest nieaktualne.
        self._pending_events.clear()
        horizon = _horizon_months()
        self._entering_months = horizon - self._schedule_months
        for domain in SEED_DOMAINS:
            if domain not in fetched_ok:
                continue
            if domain not in self._seeded:
                self._seeded.add(domain)
            else:
                getattr(self, f"_emit_{domain}")(data.get(domain))
            self._seed_domain(domain, data)
            if domain == "homework" and self._homework_gateway_answered:
                self._seeded.add(_HOMEWORK_GATEWAY_SEEDED)
        if "schedule" in fetched_ok:
            self._schedule_months = horizon

    def _emit_messages(self, messages: list[dict] | None) -> None:
        # Od najstarszej: limit kolejki odrzuca najstarsze, a ostatni element
        # (last_event) to najnowsza wiadomosc.
        # Nowosc = href spoza pelnej historii w `self.data` (jeszcze poprzedni
        # cykl) i spoza zbioru widzianych.
        history = {m.get("href") for m in (self.data or {}).get("messages", [])}
        for msg in reversed(messages or []):
            href = msg.get("href", "")
            if href and href not in self._seen_message_hrefs and href not in history:
                _add_seen(self._seen_message_hrefs, href)
                _LOGGER.debug("New message: %s", msg.get("title"))
                payload: dict[str, Any] = {
                    "sender": msg.get("author", ""),
                    "title": msg.get("title", ""),
                    "date": msg.get("date", ""),
                    "href": href,
                    "has_attachment": msg.get("has_attachment", False),
                    "initial": False,
                }
                self._queue_event(EVENT_KEY_NEW_MESSAGE, payload)
                self.hass.bus.async_fire(EVENT_NOWA_WIADOMOSC, payload)
                if (
                    self.config_entry is not None
                    and self.config_entry.options.get(
                        OPT_MESSAGE_NOTIFY, DEFAULT_MESSAGE_NOTIFY
                    )
                ):
                    href_hash = hashlib.sha1(href.encode()).hexdigest()[:10]
                    notification_id = (
                        f"librus_apix_msg_{self.config_entry.entry_id}_{href_hash}"
                    )
                    persistent_notification.async_create(
                        self.hass,
                        message=f"**{msg.get('author', '')}**: {msg.get('title', '')}",
                        title="Librus: nowa wiadomość",
                        notification_id=notification_id,
                    )

    def _emit_grades(self, grades: list[dict] | None) -> None:
        grades = grades or []
        # Chronologicznie (data, przedmiot), zeby ostatni zakolejkowany byl najnowszy.
        for grade_id, grade in sorted(
            zip(_grade_keys(grades), grades),
            key=lambda p: (p[1]["date"], p[1]["subject"]),
        ):
            if grade_id not in self._seen_grade_ids:
                _add_seen(self._seen_grade_ids, grade_id)
                _LOGGER.debug("New grade: %s %s", grade["subject"], grade["grade"])
                self._queue_event(EVENT_KEY_NEW_GRADE, {
                    "subject": grade["subject"],
                    "grade": grade["grade"],
                    "value": grade.get("value"),
                    "percent": grade.get("percent"),
                    "max_points": grade.get("max_points"),
                    "type": grade.get("type", "numeric"),
                    "weight": grade.get("weight"),
                    "date": grade["date"],
                    "category": grade["category"],
                    "description": grade.get("description", ""),
                    "comment": grade.get("comment", ""),
                    "teacher": grade["teacher"],
                })

    def _emit_upcoming_exams(self, upcoming_exams: list[dict] | None) -> None:
        for exam in upcoming_exams or []:
            exam_id = _schedule_key(exam)
            if exam_id not in self._seen_exam_ids:
                _add_seen(self._seen_exam_ids, exam_id)
                if exam.get("date", "")[:7] in self._entering_months:
                    continue  # miesiac dopiero wszedl w horyzont
                _LOGGER.debug(
                    "New exam announcement: %s %s (%s)",
                    exam.get("subject"), exam.get("title"), exam.get("date"),
                )
                self._queue_event(EVENT_KEY_NEW_EXAM, {
                    "title": exam.get("title", ""),
                    "subject": exam.get("subject", ""),
                    "category": exam.get("category", ""),
                    "date": exam.get("date", ""),
                    "time": exam.get("hour", ""),
                    "days_until": days_until(exam.get("date")),
                })

    def _emit_announcements(self, announcements: list[dict] | None) -> None:
        for ann in reversed(announcements or []):
            ann_key = (ann.get("date", ""), ann.get("title", ""))
            if ann_key not in self._seen_announcement_keys:
                _add_seen(self._seen_announcement_keys, ann_key)
                _LOGGER.debug("New announcement: %s", ann.get("title"))
                self._queue_event(EVENT_KEY_NEW_ANNOUNCEMENT, {
                    "title": ann.get("title", ""),
                    "author": ann.get("author", ""),
                    "date": ann.get("date", ""),
                    "description": _short_description(ann.get("description", "")),
                })

    def _set_absence_symbol(self, key: str, symbol: str) -> None:
        self._absence_symbols.pop(key, None)
        self._absence_symbols[key] = symbol
        while len(self._absence_symbols) > _MAX_ABSENCE_SYMBOLS:
            self._absence_symbols.pop(next(iter(self._absence_symbols)))

    def _emit_attendance(self, attendance: list[dict] | None) -> None:
        # Diagnostyka (debug, bez danych osobowych): czy usprawiedliwienie
        # zachowuje ten sam klucz wpisu na prawdziwym koncie.
        current = {_absence_key(a) for a in attendance or [] if _is_tracked_attendance(a)}
        for gone in set(self._seen_absence_keys) - current:
            _LOGGER.debug("Attendance key gone: %s", gone)
        for att in attendance or []:
            key = _absence_key(att)
            symbol = att.get("symbol", "")
            previous = self._absence_symbols.get(key)
            tracked = _is_tracked_attendance(att)
            if previous is not None and previous == symbol:
                continue
            if previous is not None:
                # Znany wpis zmienil symbol; emitujemy tylko, gdy nowy stan
                # jest sledzony (nb/u/sp/zw), zmiana na `ob` jest cicha.
                change = "justified" if (previous, symbol) == ("nb", "u") else "changed"
            elif key in self._seen_absence_keys:
                change, previous = "changed", None  # stan sprzed cache nieznany
            else:
                change = "new"
            if tracked:
                _add_seen(self._seen_absence_keys, key)
            if tracked or previous is not None:
                self._set_absence_symbol(key, symbol)
            if not tracked or (change == "changed" and previous is None):
                continue
            _LOGGER.debug(
                "Attendance key %s: %s (%s, %s -> %s)", change, key,
                att.get("date"), previous, symbol,
            )
            self._queue_event(EVENT_KEY_NEW_ABSENCE, {
                "date": att.get("date", ""),
                "subject": att.get("subject", ""),
                "type": att.get("type", ""),
                "symbol": symbol,
                "period": att.get("period"),
                "teacher": att.get("teacher", ""),
                "is_unjustified": bool(att.get("is_unjustified", False)),
                "is_late": bool(att.get("is_late", False)),
                "is_release": bool(att.get("is_release", False)),
                "change": change,
                "previous": previous,
            })

    async def _fetch_homework(self) -> list[dict[str, Any]] | None:
        """Lista HTML zadan scalona z trescia z gateway API (jesli dostepna).

        `None` tylko gdy zawiodla lista HTML (wtedy koordynator zostaje przy
        cache, a gateway nie jest pytany). Gateway bez odpowiedzi (`None` albo
        `GATEWAY_BLOCKED`) nie psuje cyklu: zostaja pozycje HTML oraz tresc
        i pozycje tylko-z-gateway z poprzedniego cyklu. Pusta lista gateway to
        naprawde brak zadan od nauczycieli. Przy wylaczniku lista jest czystym
        HTML (bez danych z poprzedniego cyklu). Do logu trafiaja same liczniki.
        """
        self._homework_gateway_answered = False
        html = await self.client.async_get_homework()
        if html is None:
            return None
        gateway = None
        if _HOMEWORK_GATEWAY_ENABLED:
            gateway = await self.client.async_get_homework_assignments()
        self._homework_gateway_answered = isinstance(gateway, list)
        previous = (self.data or {}).get("homework") if _HOMEWORK_GATEWAY_ENABLED else None
        merged, stats = merge_homework(
            html, gateway, _today(), previous, _HOMEWORK_DAYS_AHEAD,
        )
        if stats is None:
            if _HOMEWORK_GATEWAY_ENABLED:
                _LOGGER.debug(
                    "Homework gateway: blocked/unavailable, HTML only (%d)", len(html)
                )
        elif not stats["aligned"]:
            _LOGGER.debug(
                "Homework gateway: ids not aligned (html=%d), HTML only", len(html)
            )
        else:
            _LOGGER.debug(
                "Homework gateway: matched=%d gateway_only=%d html_only=%d unread=%d",
                stats["matched"], stats["gateway_only"], stats["html_only"], stats["unread"],
            )
        return merged

    def _emit_homework(self, homework: list[dict] | None) -> None:
        gateway_seeded = _HOMEWORK_GATEWAY_SEEDED in self._seeded
        for hw in homework or []:
            hw_key = _homework_key(hw)
            if hw_key not in self._seen_homework_keys:
                _add_seen(self._seen_homework_keys, hw_key)
                if hw.get("gateway_only") and not gateway_seeded:
                    continue  # pierwsza odpowiedz gateway: tylko zapamietanie
                _LOGGER.debug(
                    "New homework: %s %s (due %s)",
                    hw.get("subject"), hw.get("category"), hw.get("due_date"),
                )
                self._queue_event(EVENT_KEY_NEW_HOMEWORK, {
                    "subject": hw.get("subject", ""),
                    "category": hw.get("category", ""),
                    "teacher": hw.get("teacher", ""),
                    "topic": hw.get("topic", ""),
                    "content": _short_description(hw.get("content", "")),
                    "task_date": hw.get("task_date", ""),
                    "due_date": hw.get("due_date"),
                    "days_until": days_until(hw.get("due_date")),
                })

    def _emit_schedule(self, schedule: list[dict] | None) -> None:
        today_iso = _today().isoformat()
        for ev in schedule or []:
            ev_key = _schedule_key(ev)
            if ev_key not in self._seen_schedule_keys:
                _add_seen(self._seen_schedule_keys, ev_key)
                if ev.get("date", "") < today_iso:
                    continue  # minione dni miesiaca to kontekst, nie nowosc
                if ev.get("date", "")[:7] in self._entering_months:
                    continue  # miesiac dopiero wszedl w horyzont: wpis nie jest nowy
                _LOGGER.debug(
                    "New schedule entry: %s %s (%s)",
                    ev.get("date"), ev.get("title"), ev.get("event_type"),
                )
                self._queue_event(EVENT_KEY_NEW_SCHEDULE_EVENT, {
                    "title": ev.get("title", ""),
                    "subject": ev.get("subject", ""),
                    "category": ev.get("category", ""),
                    "description": _short_description(ev.get("description", "")),
                    "teacher": ev.get("teacher", ""),
                    "date": ev.get("date", ""),
                    "weekday": ev.get("weekday", ""),
                    "time": ev.get("hour", ""),
                    "event_type": ev.get("event_type", "other"),
                    "is_exam": bool(ev.get("is_exam", False)),
                    "days_until": days_until(ev.get("date")),
                })

    def _emit_notes(self, notes: list[dict] | None) -> None:
        # Lista jest od najnowszej; od najstarszej, zeby w buforze zostala
        # najnowsza nowa uwaga.
        for note in reversed(notes or []):
            note_id = note.get("id")
            if note_id not in self._seen_note_ids:
                _add_seen(self._seen_note_ids, note_id)
                _LOGGER.debug("New note: %s %s", note.get("date"), note.get("kind"))
                self._queue_event(EVENT_KEY_NEW_NOTE, {
                    k: note.get(k)
                    for k in ("id", "date", "text", "kind", "category", "teacher")
                })

    def _emit_behavior(self, behavior: dict | None) -> None:
        behavior = behavior or {}
        # Wpisy od najnowszego; od najstarszego, zeby w buforze zostal najnowszy.
        for entry in reversed(behavior.get("entries") or []):
            key = _behavior_entry_key(entry)
            if key not in self._seen_behavior_keys:
                _add_seen(self._seen_behavior_keys, key)
                self._queue_event(EVENT_KEY_NEW_BEHAVIOR_ENTRY, {
                    "type": "entry", **entry,
                })
        for field in _BEHAVIOR_GRADE_FIELDS:
            grade = behavior.get(field)
            if grade and (key := _behavior_grade_key(field, grade)) not in self._seen_behavior_keys:
                _add_seen(self._seen_behavior_keys, key)
                self._queue_event(EVENT_KEY_NEW_BEHAVIOR_ENTRY, {
                    "type": "grade", "field": field, "grade": grade,
                })

    def _emit_timetable(self, timetable: list[dict] | None) -> None:
        today_iso = _today().isoformat()
        for key, period in _timetable_changes(timetable).items():
            if key in self._seen_timetable_keys:
                continue
            _add_seen(self._seen_timetable_keys, key)
            if period.get("date", "") < today_iso:
                continue  # minione dni planu to kontekst, nie nowosc
            tag = lesson_tag(
                period.get("info") or {},
                struck=bool(period.get("struck")),
                day_off=bool(period.get("day_off")),
            )
            kind = TAG_KINDS[tag[0]]
            _LOGGER.debug("Timetable change: %s %s", key, kind)
            day_off = kind == "day_off"
            self._queue_event(EVENT_KEY_NEW_TIMETABLE_CHANGE, {
                "date": period.get("date", ""),
                "lesson_number": None if day_off else period.get("lesson_number"),
                "subject": "" if day_off else period.get("subject", ""),
                "time_from": period.get("time_from", ""),
                "kind": kind,
                "info": {} if day_off else dict(period.get("info") or {}),
            })

    def _annotate_messages(self, messages: list[dict] | None) -> list[dict]:
        """Mark fresh messages and return the list (in-place tagged copy)."""
        result = []
        for msg in messages or []:
            href = msg.get("href", "")
            msg["notification_dismissed"] = (
                self.read_messages_store is not None
                and bool(href)
                and self.read_messages_store.is_read(href)
            )
            result.append(msg)
        return result
