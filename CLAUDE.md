# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repozytorium

Custom Home Assistant integration **`librus_apix`** dla polskiego dziennika Librus Synergia. Dystrybucja: HACS (kategoria *Integration*). Jedyny komponent znajduje się w `custom_components/librus_apix/`.

Język w kodzie i komentarzach jest polski (`oceny`, `terminarz`, `plan_lekcji`, `zapowiedzi`, `srednia`, …) — utrzymuj ten styl.

## Branch policy (WAŻNE)

- Główny branch upstream: `main`. Repo ma dwa remote'y: `origin` (fork `jkolo/LibrusSynergiaHA`) i `upstream` (`LukMaverick/LibrusSynergiaHA`).
- **Wszystkie ficzery powstające w tej kopii integruj do brancha `develop`.** To jest aktywny branch developerski tego forka — nie merguj prosto do `main` ani nie pushuj feature branchy bezpośrednio na `origin/main`. Każdy feature branch (`feat/*`, `fix/*`) powinien być mergowany do `develop`.
- Branch `develop` powstał z renamingu `integration/choreops-extensions` (historia ciągła). Konwencja PR: feature → `develop` → (release) → `main`.
- Dotychczasowe ficzery zintegrowane do brancha: `feat/zapowiedzi-sensor`, `feat/calendar-platform`, `fix/config-entry-not-ready`, refactor v2.0.0 (12 epików), human-like sync v2.2.0 (6 PR-ów). Patrz `git log --oneline`.

## Komendy

### Środowisko testowe (Docker)

```bash
./start.sh                       # pierwsze uruchomienie: kopiuje custom_components do config/ i startuje stack
docker-compose up -d             # kolejne uruchomienia
docker-compose logs -f homeassistant
docker-compose down
```

- HA: <http://localhost:8123>
- Code Server: <http://localhost:8443> (hasło `homeassistant`)
- `docker-compose.yml` montuje `./custom_components` do `/config/custom_components` **read-only**, więc edycja w hoście jest natychmiastowa, ale zmiany zwykle wymagają restartu HA: `docker-compose restart homeassistant`.
- Reset stanu HA (usuwa konfigurację UI i config entries integracji): `rm -rf config/.storage && docker-compose restart homeassistant`.

### Testy

```bash
pip install -r requirements_test.txt
pytest tests/
pytest tests/test_init.py::test_setup_entry   # pojedynczy test
```

Testy używają `pytest-homeassistant-custom-component`, które dostarcza fixture `hass`. Mockuj `LibrusApiClient` przez `unittest.mock.patch("custom_components.librus_apix.LibrusApiClient", …)` — zobacz `tests/test_init.py` dla wzorca.

### Logging w runtime

Włączenie debug logów (już aktywne w `config/configuration.yaml`):

```yaml
logger:
  logs:
    custom_components.librus_apix: debug
    librus_apix: debug
```

### CI

W `.github/workflows/`: `hassfest.yml` (walidacja manifestu integracji HA) i `validate.yml` (HACS action z `category: integration`). Oba odpalane na push/PR/daily cron.

## Architektura

### Moduły

- `__init__.py` — `async_setup_entry`, serwisy, klasa **`LibrusApiClient`** (cienki wrapper na bibliotekę `librus-apix`, fetchery `async_get_*`).
- `coordinator.py` — `LibrusDataUpdateCoordinator`: fetch w losowej kolejności, cache, kolejka `_pending_events`.
- `sensor.py` — sensory (m.in. oceny, średnie, wiadomości, terminarz, zadania domowe, next_exam, frekwencja, per-przedmiot).
- `calendar.py` — kalendarze per config entry: `Terminarz` (z tagami w summary), `Plan Lekcji`, `Obecności`, `Oceny`, `Zadania domowe`.
- `event.py` — encje zdarzeń (`new_grade`, `new_message`, `new_exam`, `new_announcement`, `new_absence`, `new_homework`, `new_schedule_event`).
- `config_flow.py` — UI do podawania login/hasło, weryfikuje przez próbne logowanie.
- `const.py` — `DOMAIN = "librus_apix"`, `SCAN_INTERVAL = timedelta(hours=2)`.

`PLATFORMS = ["sensor", "calendar", "event"]`.

### Wzorzec koordynatora — KLUCZOWY

W `__init__.async_setup_entry` tworzony jest **jeden** `LibrusDataUpdateCoordinator` (`coordinator.py`), zapisany w `entry.runtime_data.coordinator`. Wszystkie platformy **pobierają ten sam coordinator** — nie tworzą własnego. **Nie duplikuj fetcherów** — dodaj fetcher do słownika `fetchers` w `_async_update_data()`, nowe pole do zwracanego słownika i konsumuj je w encjach.

Struktura `coordinator.data` (klucze angielskie od v2.0):
```
student_info, grades, grades_by_subject, messages,
upcoming_exams (schedule filtrowany is_exam i data ≥ dziś w chwili pobrania — dla next_exam/new_exam; sensory dodatkowo odsiewają miniony wpis o północy),
schedule (pełny terminarz od 1. dnia bieżącego miesiąca do dziś+35 dni — z minionymi dniami miesiąca; event_type, is_exam, is_day_off, description, teacher, weekday, details; BEZ `days_until`),
timetable, attendance, attendance_frequency, attendance_by_subject,
announcements, homework (30 dni, due_date ISO, bez `days_until`; `subject` = przedmiot, `topic` = temat zadania), notes (uwagi z gateway API, od najnowszej), behavior (zachowanie, {} gdy szkoła nie pokazuje), librus_averages (średnie policzone przez Librus: `{przedmiot: {"1"|"2"|"0": float|None}}`, klucze tekstowe jak po zapisie JSON), lesson_topics (zrealizowane lekcje 7 dni, od najnowszej), current_semester
```

**„Dziś” liczymy przy odczycie, w strefie HA.** Dane nie przechowują `days_until` — `time_utils.today()` (`dt_util.now().date()`, nigdy `date.today()`) i `days_until(iso)` liczą je w sensorach (`next_exam`, `terminarz` z `exams_in_N_days`, `zadania_domowe` z `due_in_N_days`, licznik dzisiejszych tematów lekcji), a `_upcoming()` odsiewa wpisy sprzed dziś. O 00:00:05 `coordinator.midnight_tick` (`async_track_time_change` w `async_setup_entry`, w `entry.async_on_unload`, dla **obu** ścieżek startu: cache i pierwszy refresh) woła `async_update_listeners()` — bez pobierania z Librusa. Horyzont terminarza = `schedule_months_ahead()` (miesiące pokrywające [1. dzień miesiąca, dziś+35 dni]). Kalendarz: `async_get_events` używa nakładania przedziałów (`end > start_date and start < end_date`, także wpisy całodzienne), więc trwająca lekcja jest w wyniku. Testy czasu: fixture `set_now` (conftest) podmienia `dt_util.now`; `freezer` zamraża też `time.monotonic` i wiesza `asyncio.sleep` w kolejnych cyklach koordynatora.

Recorder HA odrzuca atrybuty > **16 KB**, ale karty czytają stan na żywo — dlatego duże listy (`_UNRECORDED_LIST_ATTRS` w `sensor.py`: `grade_details`, `absences`, `homework`, `events`, `lessons`, …) są **pełne w stanie i wyłączone z recordera** przez `_unrecorded_attributes` (frozenset na każdej klasie sensora; HA łączy go per klasa, więc nie ustawiaj go na instancji). Nowa lista = dopisz jej klucz do `_UNRECORDED_LIST_ATTRS`. Wszystko, co zostaje zapisywane (liczniki, `latest_*`, flagi), ma się mieścić w 16 KB — skracaj teksty (`_clip`). `_fit_list(items, base_attrs, key, budget=None, priority=None) -> (items, truncated)` to tylko siatka bezpieczeństwa (256 KB na listę, flaga `<lista>_truncated`, normalnie `false`). `tests/test_attr_limits.py` buduje każdy sensor na skrajnych danych: część zapisywana < 16 KB − 512 B, listy na żywo kompletne, klasa bez wpisu w teście wywala test pokrycia.

### Bibliotekę `librus-apix` wołaj przez executor

Biblioteka `librus-apix` jest **synchroniczna**. Każde wywołanie owija `loop.run_in_executor(None, fn, …)` i przechodzi przez `LibrusApiClient._with_retry`. Stan klienta (`self._client`, `self._token`) jest chroniony `asyncio.Lock`; `_reset_auth()` zamyka pule połączeń i zeruje klienta.

- **Timeout i keep-alive**: `isolated_client()` opakowuje `client._session.request` (timeout `(10, 30)`, gdy brak własnego) i zamienia `_session.close` w no-op — biblioteka owija każde zapytanie w `with self._session`, co inaczej zamykałoby pulę po każdym GET. Prawdziwe zamknięcie to `close_client(client)`: w `_reset_auth()`, na końcu każdego `_async_update_data` (`finally` → `LibrusApiClient.close_connections()`), w `async_unload_entry` i w `config_flow.validate_input`. Nowy kod zawsze bierze klienta z `isolated_client()`.
- **`_with_retry` nie resetuje logowania przy każdym wyjątku.** `TokenError` na kliencie sprzed tego wywołania → `_reset_auth()`, logowanie, jedna ponowna próba. `TokenError` na kliencie, który *to wywołanie* właśnie zalogowało → sonda `_token_still_valid`: martwa sesja → `LibrusAuthError` (reauth), działająca → moduł niedostępny (patrz niżej). Każdy inny wyjątek (`ParseError`, timeout…) → `None` bez resetu i bez ponowienia (warning jedną linią, traceback na debug). Fetcher gateway API musi zamieniać `AuthorizationError` z `refresh_oauth()` i HTTP 401 na `TokenError` (`_refresh_oauth`, `_gateway_get`), a zły kształt odpowiedzi zwracać `None` bez wyjątku.

### Resilience: maintenance Librusa i błędy logowania

Librus ma okresowe przerwy (zwykle raz dziennie). Wzorzec:
- `async_setup_entry` rzuca `ConfigEntryNotReady` jeśli pierwsze logowanie się nie uda (przerwa, błąd chwilowy) — HA retryuje setup z exponential backoff. Stan logowania (`AuthState`: licznik odrzuceń, backoff, blokady modułów) żyje w `hass.data[DOMAIN][entry_id]`, więc przeżywa ponowne tworzenie klienta przy retry setupu: pierwsze odrzucenie hasła → `ConfigEntryNotReady` (+ backoff 5 min), drugie z rzędu → `ConfigEntryAuthFailed` (reauth). Po pierwszym odrzuceniu kolejny refresh jest planowany na koniec backoffu (`credential_retry_delay`), nie za pełny interwał. Config flow rozróżnia `invalid_auth` (`AuthorizationError`/`TokenKeyError`) od `cannot_connect`.
- **Tabela logowania** (`async_authenticate` rzuca wyjątki, nie zwraca `False`):

  | Sytuacja | Wyjątek / skutek |
  |---|---|
  | `MaintananceError` | `LibrusMaintenanceError` → `None`, nie liczone |
  | `requests.RequestException`, `ValueError`, `KeyError`, `IndexError` i inne | `LibrusTransientError` → `None`, nie liczone; krótka blokada logowania 120 s (żeby reszta cyklu nie logowała się od nowa; dotyczy też przerwy serwisowej) |
  | logowanie zablokowane backoffem | `LibrusTransientError` |
  | `AuthorizationError` / `TokenKeyError` | licznik porażek, backoff `_auth_blocked_until` 5 min ×2 do 2 h; pierwsze odrzucenie → `LibrusTransientError`, drugie z rzędu → `LibrusAuthError` |

  Udane logowanie zeruje licznik i backoff.
- **Walidacja sesji**: cykl zaczyna się od `student_info`, reszta fetcherów idzie w losowej kolejności.
- **Moduł bez dostępu**: „Brak dostępu” zaraz po świeżym logowaniu, przy działającej sesji (sonda OK) blokuje etykietę w `_with_retry` (`self._no_access`): 1 h za pierwszym razem, 24 h przy powtórce, info w logu raz. Sonda sesji jest trójstanowa (`_token_still_valid`: True / False / None) — niejednoznaczna (timeout) oznacza `None` bez blokady i bez reauth. Bez blokady: usługi na żądanie (`message_content`, `attachment`), `student information` i `grades` (oceny same zwracają `[]`).
- W `_async_update_data`: pobranie ocen `None` → poprzednie dane z cache (`self.data`). Gdy oceny są, każda sekcja z `None` zostaje przy poprzednich danych (`_keep(new, key)`: `schedule`, `timetable`, `attendance`, `announcements`, `upcoming_exams`, `homework`, `notes`, `lesson_topics`); `[]` jest poprawnym wynikiem. Fetchery terminarza i planu dostają poprzednią listę (`previous=`) i dla nieudanego miesiąca/tygodnia wstawiają z niej wpisy z tego zakresu; `None` zwracają dopiero, gdy nie udał się żaden. Częściowe pobranie jest raportowane (`take_partial()`) i takiej dziedziny nie seedujemy ani nie emitujemy w tym cyklu. Cykle, w których fetchery pominięto przez logowanie/przerwę (`take_login_skipped()`), nie liczą się do repair issue „biblioteka przestarzała”. To zapobiega znikaniu encji z dashboardu podczas maintenance'u.

### Logika semestru

`_current_semester()` w `__init__.py`: miesiące 9–1 → semestr 1, 2–8 → semestr 2; dane Librusa mają pierwszeństwo: jeśli w bieżącym roku są już oceny (albo niepusta średnia) semestru 2, to semestr 2 nawet w styczniu — `LibrusApiClient.grades_semester` ustalone przy pobraniu ocen, koordynator używa go dla `current_semester` (fallback na regułę miesięcy) (lipiec/sierpień traktowane jako semestr 2), data z `dt_util.now()`; koordynator woła tę samą funkcję. Wszystkie pobrania ocen (numeric + descriptive) są **filtrowane do bieżącego semestru** już w warstwie `LibrusApiClient`.

### Parsowanie ocen do średniej

Wartość oceny czyta jeden parser: `grade_values.parse_grade_value(grade, desc=None) -> (skala, procent)`. Skala 1–6: `+` dodaje `0.5`, `-` odejmuje `0.25`, znak może stać przed cyfrą (`+5`) lub po niej (`5+`), dozwolone ułamki (`4,5`) i `a/(a+1)` (`4/5` = 4,5); wynik zawsze w [1, 6] (`6+` = 6); `0`, `np`, `T` itp. → `None`. Procent: `95%`, `14/20`, liczba całkowita > 6, liczba w kategorii z zakresem punktów (`kartkówka (0-10)`: `5` = 50 %) albo ocena punktowa (`type == "points"` z policzonym `percent`; bez niego `(None, None)` — surowych punktów nie czytamy jako procentów; `desc` to wpis oceny jako słownik). Z parsera korzystają pole `value`/`percent` w `async_get_grades` i średnie. `_grade_average()` w `sensor.py` liczy **tylko skalę 1–6**, `_grade_average_percent()` (atrybut `average_percent`) tylko wyniki procentowe/punktowe, liczone sumą punktów / sumą maksimów (100/100 + 14/20 = 95) — nie mieszamy jednostek w jednym stanie z `state_class = MEASUREMENT` (przedmiot z samymi ocenami punktowymi ma więc stan `None`, a procent w `average_percent`). Średnia ważona tylko tam, gdzie Librus podaje dane: `counts is False` lub `weight == 0` → pomijana, `weight is None` → waga 1, oceny z `corrected_by` pomijane. Brak linii „Licz do średniej”/„Waga” w dymku = `None` (nie `False`/`0` jak w `librus-apix`) — dla szkół bez wag wychodzi zwykła średnia. Sensory średnich (`LibrusSredniaOcenSensor`, `LibrusSredniaPrzedmiotuSensor`) mają `state_class = MEASUREMENT` — HA automatycznie rysuje wykres historyczny.

`librus-apix` skleja linie tooltipu (`.replace("<br/>", "")`), więc `desc` wygląda jak „Licz do średniej: takWaga: 2” — `_COUNTS_RE` łapie `tak|nie`, a `_parse_descriptive_desc` dzieli po znanych kluczach (`_DESC_KEYS`; wartość trwa do następnego klucza; klucz po spacji to zwykły tekst, z wyjątkiem kluczy zawsze zaczynających linię: Komentarz, Poprawa oceny, Licz do średniej, Waga, Dodał). `_grade_description_text` daje `description_text`: „Treść oceny” (nowy schemat ocen opisowych: `Obszar`/`Treść oceny`) albo druga linia „Ocena:” (T/np); w atrybutach przycięte do 80 znaków (komentarze do 200; `latest_grade` idzie przez `_grade_detail`). Oceny opisowe pokazujemy dla każdego niepustego symbolu (W/Z/N/OO → `value=None`); kategoria = `Kategoria` | `Obszar` | `Umiejętność` | `Obszar oceniania`.

**Oceny punktowe** (sekcja „Oceny punktowe”, wiersze z `img#przedmioty_OP_*`) pomija `get_grades`. `_parse_point_grades` czyta je z HTML-a `pages[-1]` zapamiętanego już dla zachowania (bez nowego zapytania); `max_points` i `percent` z zakresu w kategorii „(0-100)”. `_merge_point_grades` łączy z ocenami z biblioteki po `(przedmiot, data ISO, ocena)` — wygrywa wersja punktowa, po jednej na każdą ocenę punktową, ale tylko wpis o tej samej kategorii (z zakresem „(0-N)” albo po jego usunięciu); zwykła „5” z tego samego dnia i inną kategorią zostaje. Błąd parsera sekcji punktowej oznacza cykl jako częściowy (`take_partial()` zawiera `grades`: bez seedowania), a koordynator dokleja punktowe oceny z poprzedniego cyklu. Dodanie takich wpisów wymagało podbicia `SEEN_SCHEMA` (pierwsze pobranie po aktualizacji tylko zapamiętuje).

**Średnie Librusa**: `get_grades` zwraca `_avg` (Gpa per przedmiot i okres 1/2/0); `_librus_averages` zamienia je na `librus_averages` („-” i 0,0 → `None`) i odkłada w buforze klienta, który koordynator odbiera `async_get_librus_averages()` po pętli fetcherów (jak `_behavior`; `None` → cache). Atrybut `librus_average` sensorów przedmiotu bierze okres z `current_semester`; stan sensora zostaje nasz.

`grade_corrections.link_grade_corrections`: przy kilku pasujących kandydatach do „Poprawa oceny” rozstrzyga sąsiedztwo — `librus-apix` dokleja grupy `[ocena, poprawa]` z nawiasów po zwykłych ocenach, więc oryginał to kandydat tuż przed poprawą; bez takiego sąsiada oryginału nie zgadujemy.

### Sensory tworzone dynamicznie

`async_setup_entry` w `sensor.py` tworzy sensor per przedmiot (`LibrusPrzedmiotSensor` + `LibrusSredniaPrzedmiotuSensor`) na podstawie kluczy `oceny_wg_przedmiotu` z **pierwszego refreshu**. Nowy przedmiot pojawiający się w trakcie sesji nie utworzy nowych encji bez restartu integracji — to świadoma decyzja.

### Eventy do automatyzacji

Od v3.0 zdarzenia to **encje `event.*`** (`event.py`), nie `hass.bus`. Koordynator w `_enqueue_events` dokłada payload przez `_queue_event` do **listy** `_pending_events[<klucz>]` (limit 10 na klucz, najstarsze odrzucane z warningiem), a encja zdarzenia odbiera całą listę przez `consume_pending_events(key)` i dla **każdego** elementu woła `_trigger_event` + `async_write_ha_state()` — N nowych elementów w cyklu to N zmian stanu (automatyzacje: `mode: queued`, patrz README). Stan encji zdarzenia to znacznik czasu z dokładnością do ms, więc encja (`_async_emit`) rozdziela kolejne elementy o 5 ms (`asyncio.sleep`, w zadaniu `eager_start`) — każdy ma inny stan i wyzwalacze `to:`/`from:` widzą wszystkie. Elementy są kolejkowane od najstarszego (wiadomości, ogłoszenia, uwagi, oceny po `(data, przedmiot)`), więc limit 10 odrzuca najstarsze, a `last_event` to najnowszy. Klucze: `new_message`, `new_grade`, `new_exam`, `new_announcement`, `new_absence`, `new_homework`, `new_schedule_event`, `new_note`, `new_behavior_entry`, `new_timetable_change`. Wyjątek: `librus_apix_nowa_wiadomosc` nadal leci też na bus (z `initial: false`; pierwsze pobranie wiadomości tylko je zapamiętuje, bez zdarzeń).

**Pierwsze udane pobranie dziedziny tylko zapamiętuje stan** w zbiorach `_seen_*`. **Bez limitu LRU:** „widziane” = klucze z ostatnich kompletnych danych dziedziny i zbiór jest podmieniany w całości po każdym kompletnym cyklu (`_seed_domain` po `_emit_*`; nowe = obecne − widziane) — stały limit przy >N kluczach robiłby z każdego wpisu „nowy” w każdym cyklu. Wyjątek: wiadomości (pobieranie przyrostowe) — `_seen_message_hrefs` tylko przybywa. `_enqueue_events` zaczyna od `_pending_events.clear()` (konsumenci odbierają synchronicznie po odświeżeniu; kolejka wyłączonej encji nie może wisieć). Stan „dziedzina zapamiętana” to `coordinator._seeded` (zbiór kluczy z `SEED_DOMAINS`), **zapisywany w cache** (`_seeded` obok `_saved_at`), więc przeżywa restart. `_async_update_data` przekazuje do `_enqueue_events(data, fetched_ok)` dziedziny z udanym pobraniem (`None` ≠ udane; pochodne: `upcoming_exams`←`schedule`, `behavior`←oceny): dziedzina spoza `_seeded` jest tylko seedowana i dopisywana do `_seeded`, dziedzina spoza `fetched_ok` pomijana. `_first_run` służy już tylko do pominięcia jittera. Nowa domena zdarzeń = nowy `_seen_*` + wpis w `SEED_DOMAINS` + `_seed_domain` + `_emit_<domena>`.

**Nieobecności** (`new_absence`): klucz = `href` wpisu, a bez niego `data|lekcja|przedmiot` (`_absence_key`; symbol NIE jest w kluczu). `_absence_symbols` (klucz → ostatni symbol) jest zapisywany w cache obok `_seeded` (`_absence_symbols` w pliku, zerowany przy innym `SEEN_SCHEMA`). Zmiana symbolu znanego wpisu daje to samo zdarzenie z `change`: `justified` (`nb`→`u`) albo `changed`, `previous` = stary symbol; nowy wpis `change: new`. Emitują `nb`/`u`/`sp`/`zw`; zmiana na `ob` jest cicha. **Oceny** (`new_grade`): klucz `(przedmiot, data, ocena, kategoria, n)`, gdzie `n` to numer wystąpienia identycznej czwórki (dwa „+” tego samego dnia = dwa zdarzenia); zmiana kategorii istniejącej oceny daje nowy klucz (świadomie akceptowane); payload ma `comment`. **Miesiąc wchodzący w horyzont terminarza:** `_schedule_months` (miesiące „YYYY-MM” z ostatniego kompletnego cyklu, zapisywane w cache obok `_absence_symbols`) — wpisy miesiąca, którego tam nie było, są tylko seedowane (istnieją od tygodni), bez `new_schedule_event`/`new_exam`. `is_recent`/`has_new_*` liczy się przy odczycie (`time_utils.is_recent`), nie jest w danych. Domena `timetable` wymaga też pełnego terminarza (klucze dni wolnych zależą od niego). **Zmiany planu** (`new_timetable_change`, domena `timetable` w `SEED_DOMAINS`): `_timetable_changes` liczy tagi z `lesson_tags.lesson_tag` (zastępstwo/odwołanie/przesunięcie — klucz `(data, nr lekcji, kod tagu)`; dzień wolny — jeden `(data, "day_off")` na dzień); `fetched_ok` ma `timetable` tylko dla pełnego pobrania bez `take_partial()` (czyli bez brakującego tygodnia i bez awaryjnego parsera); zmiany sprzed dziś nie emitują (tak samo wpisy terminarza). `restore_from_cache(cached)` ustawia dane, seen-sety, `_seeded` i symbole nieobecności przy starcie z cache.

**Wersja schematu kluczy `SEEN_SCHEMA`** (`const.py`) — cache zapisuje ją razem z `_integration_version`. Gdy zmieniasz kształt kluczy `_seen_*`, podbij `SEEN_SCHEMA` (NIE `STORAGE_VERSION` w `_data_store.py` — to format pliku, jego zmiana kasuje cache): dane z cache zostają (szybki start), ale `_seeded` jest zerowane i każda dziedzina zostanie od nowa tylko zapamiętana. Inna `_integration_version` w cache planuje odświeżenie za 60 s. Encje muszą tolerować brak nowych pól w danych ze starego cache (`.get`).

### Frekwencja

Lista HTML (`get_attendance`) ma tylko nieobecności/spóźnienia/zwolnienia — **bez obecności**, więc nie licz z niej procentów (dawało 0,0). `attendance_frequency` i `attendance_by_subject` liczy `async_get_attendance_stats` z gateway API: `Attendances` (wszystkie wpisy, typ 100 = `ob`) + hurtowe `Lessons`/`Subjects` do mapowania lekcja→przedmiot (pojedyncze zapytania tylko awaryjnie, limit 30). Definicja jak w `librus-apix`: obecny = `ob`/`sp`/`wy`, mianownik = wszystkie wpisy — ta sama per przedmiot i ogółem. Lista HTML zostaje dla szczegółów nieobecności (daty, tematy, nauczyciele).

### Zachowanie

`librus-apix` nie parsuje wiersza „Zachowanie” ze strony ocen. `async_get_grades` na czas `get_grades` owija `client.post`, zapamiętuje HTML odpowiedzi `GRADES_URL` i parsuje go `_parse_behavior` — **bez drugiego zapytania**. Koordynator odbiera wynik przez `async_get_behavior()` zaraz po pętli fetcherów (kolejność jest losowa; odbiór czyści bufor, `None` = oceny się nie pobrały → cache). Sensor `zachowanie` (tekst: wystawiona przed przewidywaną) jest zawsze; `punkty_zachowania` (pkt, `MEASUREMENT`) tworzy listener dopiero, gdy `system == "points"` — stan liczbowy i tekstowy w jednej encji psułby historię. `new_behavior_entry` leci dla nowych wpisów punktowych (`type: entry`) i nowych ocen (`type: grade`).

### Uwagi

`async_get_notes` czyta JSON z gateway API (`/gateway/api/2.0/Notes`, `Notes/Categories`, `Users`) po `client.refresh_oauth()` — jak `librus-apix` przy frekwencji. Zła odpowiedź `Notes` zwraca `None` **bez wyjątku**: wyjątek w `_with_retry` robi `_reset_auth()`, więc szkoła bez modułu uwag logowałaby się od nowa co cykl. `Positive`: 0 → `negative`, 1 → `positive`, 2 → `neutral` (wg forka procaktomasz, sprawdzone na prawdziwych kontach).

### Tematy lekcji

`async_get_completed_lessons` czyta stronę „Zrealizowane lekcje” (ostatnie 7 dni) **własnym parserem** `_parse_completed_lessons` — `librus_apix.completed_lessons` zakłada stałą liczbę kolumn (część szkół ma „e-Tablica”) i rzuca `ParseError` na całą stronę. Strony po 15 wpisów; dla numeru poza zakresem Librus zwraca ostatnią stronę ponownie, więc pętla kończy się na krótkiej stronie albo stronie bez nowych wierszy (limit 6). Koordynator dokleja `topic` do lekcji `timetable` po `(date, lesson_number)` (`_attach_topics`), kalendarz planu dopisuje „Temat:” do opisu.

### Sensory planu (dziś, jutro, następna lekcja)

`plan_view.py` (czyste funkcje nad `coordinator.data["timetable"]`, „teraz” z `dt_util.now()`) + klasy `LibrusPlanDaySensor`/`LibrusNextLessonSensor` w `sensor.py`. Lekcja „odbywa się”, gdy nie jest `struck`, nie ma `day_off` i jej tag (`lesson_tags`) to nie `ODWOLANE`/`WOLNE`. „Dziś” = dziś do końca ostatniej lekcji, potem najbliższy dzień z lekcjami; „jutro” = kolejny po „dziś” (dzień z samymi odwołanymi/wolnymi lekcjami się nie liczy). Stan planu = liczba lekcji, które się odbywają, `None` (+ `date: None`), gdy plan nie obejmuje takiego dnia; lista `lessons` zawiera też odwołane, z tagiem; temat ≤ 100 znaków. `room` z `teacher_and_classroom` (osobnego pola sali parser nie daje): grupy po " / ", w każdej części ostatnie małe `s. N` / `sN` / `sala N` (rozróżnia wielkość liter — inicjał „S.” i nazwiska typu „Salamon” nie pasują), wiele sal łączone " / ". Godziny lekcji to czas polski: `time_utils.school_datetime` (`ZoneInfo("Europe/Warsaw")` → strefa HA), używane też w `calendar.py`; „dziś” liczone w czasie polskim. Atrybut `days_ahead` (0 = dziś; `None` bez danych). Lekcje bez poprawnych godzin zostają w `lessons` (bez godzin), ale nie liczą się do stanu, granic ani następnej lekcji. Widok liczony raz na zapis stanu (`_refresh`). Odświeżanie: aktualizacje koordynatora i tick północy oraz `async_track_point_in_time` na najbliższy początek/koniec lekcji (przeplanowywany po odpaleniu i po każdej aktualizacji, zdejmowany w `async_on_remove`) — bez ticku co minutę.

### Zadania domowe

`async_get_homework` używa tylko `get_homework` (lista) — **nie wołaj `homework_detail`**. Daty z Librusa to sklejone komórki („2026-10-02 piątek”) — parsuj przez `_parse_librus_date`. Przy błędzie coordinator zostawia poprzednią listę z cache.

**Pola** (od v4.1 — `librus-apix` buduje `Homework` pozycyjnie z komórek wiersza, więc `hw.lesson` to komórka 0 = **Przedmiot**, a `hw.subject` komórka 2 = **Temat**): `subject` = przedmiot szkolny (`hw.lesson`), `topic` = tytuł zadania (`hw.subject`), `category`, `teacher`, `task_date`, `due_date`, `due_date_raw`, `days_until`, `href`. Pola `lesson` już nie ma. Test wołający parser biblioteki na HTML wiersza pilnuje kolejności kolumn.

**Treść z gateway API** (od v4.1): lista `HomeWorkAssignments` z gateway API jest **dozwolona** (`async_get_homework_assignments`: `_refresh_oauth` + GET listy), `homework_detail` nadal **zakazany**. Dopiero po udanym `refresh_oauth` 401/403 na liście albo kod dostępu w JSON-ie to konto bez modułu (np. rodzica), nie wygasła sesja: blokada `homework_assignments` (`_block_no_access`, licznik przywracany po `_with_retry`, więc powtórka = doba) i sentinel `GATEWAY_BLOCKED` (≠ prawdziwie pusta lista `[]`) — **bez** `_reset_auth` i ponownego logowania. 401/403 z samego `refresh_oauth` idzie zwykłą ścieżką `TokenError`; 4xx/5xx i brak pola → `None` bez blokady. Słowniki `Lessons`/`Subjects`/`Users`/`HomeWorkAssignments/Categories` cache w kliencie: 24 h, odświeżane wcześniej przy braku potrzebnego Id (najwyżej co 6 h), porażka (HTTP ≥ 400, zły JSON) pamiętana 6 h; pobierane tylko gdy lista niepusta. Imię nauczyciela to „Imię Nazwisko” — kolejność w kolumnie HTML nie jest sprawdzona na prawdziwych danych.

Scalanie to czysta funkcja `homework_merge.merge_homework`, wołana z `coordinator._fetch_homework` (lista HTML najpierw — gdy zawiedzie, zwraca `None` i gateway nie jest pytany). Pozycje łączy `id` = `str(int(...))` z `href` HTML i `Id` gateway (duplikaty id w gateway liczą się raz). Dopasowane dostają `content` i `source="gateway"`, tylko-HTML `source="html"`. Pozycje tylko-gateway (`gateway_only: True`) dodajemy **tylko gdy id są zgodne w tym cyklu**: dopasowano ≥ 1 pozycję, albo lista HTML jest pusta, a poprzedni cykl miał dopasowanie; gdy obie listy niepuste i dopasowań 0 → „ids not aligned”, sam HTML. Dodatkowo pomijamy gateway-only z tym samym (termin, przedmiot) albo (termin, temat) co pozycja HTML oraz spoza okna [dziś, +30 dni]. Gateway bez odpowiedzi (`None`/`GATEWAY_BLOCKED`) → HTML + `content` dopasowanych id i **tylko poprzednie pozycje `gateway_only`** (w oknie) z poprzedniego cyklu; `[]` → sam HTML. Przy wyłączniku `previous=None` (czysty HTML).

**Klucz „nowego zadania”** to `("id", id)` (zmiana tematu to nie nowe zadanie), bez id — stara krotka `(subject, due_date_raw, category, topic)`; `SEEN_SCHEMA` 5. Pozycje tylko-gateway nie wracają jako „nowe”: ich klucze zostają w zbiorze widzianych, gdy gateway nie odpowiedział (`_seen_homework_gateway_keys`), a pierwsza odpowiedź gateway w historii dziedziny tylko je seeduje — stan „gateway zaseedowany” to pseudo-dziedzina `homework_gateway` w `_seeded` (trwała w cache). `content`: pełna w danych i kalendarzu, ≤ 300 zn. w atrybutach sensora (każda pozycja, flaga `content_truncated` gdy przycięte), ≤ 500 w payloadzie `new_homework`. `_HOMEWORK_GATEWAY_ENABLED` w `coordinator.py` to wyłącznik (False → gateway nie jest wołany). Log debug „Homework gateway: matched/gateway_only/html_only/unread” to same liczniki (`unread` = pozycje gateway bez czytelników w `StudentsWhoRead`); „blocked/unavailable” i „ids not aligned” bez liczników.

### Privacy: nie pobieraj treści wiadomości

`async_get_messages` używa `get_received` i wyciąga tylko `author`, `title`, `date`, `href`, `unread`, `has_attachment`. **Nie wołaj funkcji `get_message_content` / nie otwieraj `href`** — to oznaczyłoby wiadomość jako przeczytaną w Librusie, a użytkownik zauważy. Komentarz w README ostrzega o tym; zachowaj tę umowę przy rozszerzaniu.

`async_get_messages` pobiera przyrostowo (strony od najnowszej, stop po stronie ze znanym `href`) i zwraca **wszystkie** wiadomości z pobranych stron — nowe i znane ze świeżymi wartościami (`unread`), bez dodatkowych zapytań. Po stronie granicznej doczytuje dalsze strony (łącznie max 5 na cykl), dopóki znane nieprzeczytane (`unread_hrefs`) nie pojawią się na pobranych stronach (wiadomość przesunięta na dalszą stronę i przeczytana w Librusie). Koordynator scala po `href` (`_merge_messages`: duplikaty świeżych odrzucone, świeże wygrywa, pola tylko lokalne zostają, `notification_dismissed` liczy `_annotate_messages` ze store); wpisy z historii nowsze (data ściśle większa) niż najstarsza pobrana wiadomość, a nieobecne w świeżych, to usunięte w Librusie i wypadają. O „nowości” wiadomości decyduje brak `href` zarówno w `_seen_message_hrefs`, jak i w pełnej historii `self.data["messages"]` (poprzedni cykl).

**Załączniki** (`download_attachment` / `async_download_attachment`): adres po zdjęciu `https://synergia.librus.pl` musi pasować do `^/wiadomosci/pobierz_zalacznik/[0-9]+/[0-9]+$` (`attachment_path`) — inaczej `ServiceValidationError` (`invalid_attachment_url`) i zero zapytań. Każdy adres zapytania przechodzi `_is_librus_url`: https, port 443, host `librus.pl`/`*.librus.pl` liczony parserem transportu (urllib3), bez `\`, `@`/userinfo, białych znaków i znaków sterujących (`urlsplit` rozjeżdża się z `requests` na `https://evil.com\@a.librus.pl/`); `http://*.librus.pl` w `Location` jest podnoszone do https. Przekierowania idą ręcznie (`allow_redirects=False`), wspólny budżet 3 przekierowań na cały przepływ (pierwszy hop też), 307/308 zachowują metodę i ciało. Pierwszy hop na logowanie albo HTML zamiast pliku → `TokenError` (`_with_retry` loguje ponownie). Odpowiedź końcowa: 2xx, niepusta, `stream=True`, max 25 MB; `text/html` z ciałem zaczynającym się od `<html`/`<!doctype`/`<head` to błąd (`AttachmentDownloadError`). Nazwa pliku: `filename*` ma pierwszeństwo, RFC 2047, bez ścieżek, `..`, `:`, znaków Cc/Cf, do 200 znaków z rozszerzeniem.

### Parsery planu i terminarza

`async_get_timetable_events` i `async_get_schedule_events` czytają HTML **własnymi parserami** (`timetable_parser.parse_week`, `schedule_parser.parse_month`; czyste funkcje HTML → dane, z `no_access_check` — `TokenError` przechodzi do `_with_retry`), a nie `librus_apix.timetable`/`schedule`. Zapytanie (`_fetch_timetable_week`, `_fetch_schedule_month`) robi `client.post` poza `try`.

- **Plan lekcji**: z komórki bierzemy wpisy `div.text` bez rodzica `<s>` (przesunięta lekcja to dwa wpisy: przekreślony „stąd” i bieżący „tutaj”); gdy wszystkie są przekreślone, zostają i `struck=True` (lekcja przeniesiona stąd, nic w zamian = odwołana). Opis zmiany (`info`) bierzemy z `<a>` tuż przed wpisem, inaczej z pierwszego `<a>`; linie dymka bez „: ” są pomijane. Nauczyciel to tekst wpisu bez `<b>` przedmiotu i bez wiodącego myślnika — myślniki w nazwie przedmiotu („praktyczno-techniczne”) i nazwisku nie przeciekają. Lekcje mają `struck` (parser) i `day_off` (koordynator). Przy fallbacku kotwica `<a>` tuż przed `<s>` (podpowiedź wpisu przekreślonego) nie jest dziedziczona przez wpis bieżący.
- **Terminarz**: `hour`/`hour_to` z dwóch pierwszych `HH:MM` wpisu, numer lekcji z „nr”/„: N” **po usunięciu godzin** (inaczej „Czas: 08:55” dawało lekcję 8), wiersz „Czas:”/„Godziny:” nie jest przedmiotem, pierwszy link `http` (np. „Dołącz”) trafia do `link` i nie do przedmiotu, dymek dzielony po `<br>` i `<br />`. `Opis` jest wieloliniowy: po `Opis` tylko `Data dodania` zaczyna nowe pole, każda inna linia (także „Typ: …”, „Zbiórka 7:30”, URL) dopisuje się **w oryginale** do `Opis` (`schedule_parser.fold_lines`); `Opis` nie powtarza się w `details`. `clean_details` odbudowuje linie z `Event.data` biblioteki (ścieżka awaryjna). Numer lekcji bez dwukropka tylko jako „nr lekcji N”/„lekcji nr N” (nie „Sala nr 12”). Przedmiot zastępstwa (przedmiot == tytuł) bierzemy z `na lekcji nr: N (przedmiot)` (`substitution_subject`, także na ścieżce awaryjnej).
- **Fallback do biblioteki** tylko przy `ParseError`/`ValueError` naszego parsera (per tydzień/miesiąc), z warningiem i flagą `_fallback_used`; błędy sieci i `TokenError` idą normalną ścieżką. Odpowiedź jest podawana bibliotece ponownie (bez drugiego POST). `take_fallback()` raportuje sekcje; 3 cykle z rzędu z fallbackiem planu/terminarza tworzą repair issue `librus_parser_fallback` (czyszczony po czystym cyklu). Sekcja z fallbackiem trafia też do `take_partial()` — dane pokazujemy, ale cykl nie emituje i nie seeduje zdarzeń tej dziedziny (wyniki biblioteki sklejają przesunięcia, wyglądałyby jak nowe wpisy). Wstawianie wpisów z `previous=` za nieudany tydzień/miesiąc działa jak dotąd.
- **Dni wolne w planie**: koordynator wywołuje `_mark_days_off(timetable, schedule)` w obu gałęziach wyniku (także z cache): na kopiach ustawia `day_off` True/False na **każdej** lekcji wg dat wpisów `is_day_off` (bez `teacher_absence`); stara wartość z cache nie przeżywa usuniętego dnia wolnego; minione dni wolne (terminarz sięga od 1. dnia miesiąca, ale poniedziałek bieżącego tygodnia może wypaść w poprzednim miesiącu) są dodatkowo brane z poprzedniego planu (`_past_days_off`). Kalendarz planu: `[WOLNE]` > `struck` → `[ODWOLANE]` > klucz „przesuni” → `[PRZESUNIETA]` > `[ZASTEPSTWO]` (przekreślona komórka też ma klucz „przesunięcie”, dlatego `struck` wygrywa).
- **Tożsamość**: `_schedule_key` = `("href", href, data)`, gdy wpis ma link, inaczej `("content", data, przedmiot, tytuł)`; zmiana tytułu nie daje „nowego wpisu”. `new_exam` używa tego samego klucza, a `href` łączy się z datą: przeniesiony sprawdzian alarmuje ponownie, przemianowany nie. Payload `new_schedule_event`: `description` ≤ 500 znaków (`_short_description`); atrybuty sensora zostają kompaktowe (`_SCHEDULE_DESCRIPTION_MAX`).

### Klasyfikacja eventów terminarza

`schedule_types.classify_event` (czysta funkcja) klasyfikuje wpis do `event_type`; haystack = tytuł + przedmiot + `Kategoria` + `Typ`, znormalizowane (`fold` — bez polskich znaków, więc słowa kluczowe pisz ASCII: „kartkow”, nie „kartków”), plus fragmenty w `href`. `Nauczyciel` nie wchodzi do haystacka (nazwisko „Test”). Kolejność (pierwsza pasująca wygrywa): `teacher_absence` (subject „Nieobecność:”; Librus linkuje je przez `szczegoly_wolne`, ale uczeń ma wtedy zajęcia) > `day_off` (frazy: „dzień wolny”, „wolne/wolny od zajęć”, „dzień dyrektorsk…”, „ferie zimowe/letnie/…”, tytuł zaczynający się od „Ferie”/„Przerwa świąteczna”, `href` z `wolne`; same rdzenie dają fałszywe dni wolne: „Sprawdzian dyrektorski”) > `cancelled` („odwołan…” — „Kartkówka odwołana” to nie sprawdzian) > sprawdziany: `exam` (sprawdzian), `quiz` (kartkow…), `class_test` (praca klasowa, klasówka), `assessment` (praca kontrolna), `essay_test` (wypracowanie klasowe), `test` (`\btest\b`) > `substitution` („zastępstw…” albo „na lekcji nr”, o ile nie ma „przesuni…”) > `lesson_shift` > `trip` (wycieczk…, wyjście, wyjazd) > `parent_meeting` (zebranie, wywiadówka) > `reading` > `other`. `is_exam` = jeden z sześciu typów sprawdzianów (`EXAM_TYPES`), `is_day_off` = `day_off`. `reading` ma najniższy priorytet i jako jedyny sprawdza też `Opis` z tooltipa — Librus nie ma kategorii dla lektur, wpis to „Inne.” z opisem „Lektury - …”; `Opis` o „sprawdzianie” nie robi z wpisu sprawdzianu. Z `Event.data` wyciąga `description` (`Opis`, wieloliniowy) i `teacher` (`Nauczyciel`); literal `"unknown"` z biblioteki jest pomijany. Calendar `Terminarz` zamienia `event_type` na prefix `[TAG]` w summary (zobacz `EVENT_TYPE_TAGS` w `calendar.py`: m.in. `ODWOLANE`, `ZASTEPSTWO`, `PRZESUNIECIE`, `WYCIECZKA`, `ZEBRANIE`) — to umożliwia użytkownikom filtrowanie po regexie w automatyzacjach. Karta `librus-schedule-card` pokazuje nowe typy w sekcji „Zmiany i wydarzenia” (`show_notices`); po zmianie `frontend/src` przebuduj bundle (`npm run build` w `frontend/`).

## Konwencje

- **`unique_id` encji**: zawsze prefix `f"{config_entry.entry_id}_…"` żeby wiele dzieci (wiele config entries) nie kolidowało.
- **`device_info` współdzielone** przez `_device_info()` w `sensor.py` i `calendar.py` — wszystkie encje danego config entry trafiają do jednego device "Librus - {imię ucznia}".
- Manifest `version` bumpuj przy każdym wydaniu (HACS go używa) w `manifest.json`.
- `hacs.json` deklaruje minimalną wersję HA — sprawdź przy zmianach API HA.
