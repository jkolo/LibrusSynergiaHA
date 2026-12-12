# 🎓 Librus APIX Integration for Home Assistant

[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20A%20Coffee-ffdd00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/LukMaverick)

Integracja Home Assistant z systemem Librus Synergia, umożliwiająca monitorowanie ocen, wiadomości i innych danych szkolnych.

## ✨ Funkcje

- 📊 **Monitoring ocen** - wszystkie oceny ze wszystkich przedmiotów
- 📈 **Statystyki** - średnie ocen, liczba ocen, trend
- 📧 **Wiadomości** - najnowsze wiadomości z dziennika
- 🔔 **Powiadomienia** - automatyczne powiadomienia o nowych ocenach/wiadomościach
- 🏠 **Dashboard** - piękne karty w Home Assistant

## 🚀 Sensory

Integracja tworzy następujące sensory:

| Sensor | Opis | Wartość |
|--------|------|---------|
| `sensor.librus_uczen` | Informacje o uczniu (klasa, wychowawca, szkoła) | imię i nazwisko |
| `sensor.librus_szczesliwy_numerek` | Szczęśliwy numerek dnia | numer |
| `sensor.librus_oceny` | Wszystkie oceny bieżącego semestru | liczba ocen |
| `sensor.librus_srednia_ocen` | **Globalna średnia** ze wszystkich przedmiotów | float (wykres 📈) |
| `sensor.librus_wiadomosci` | Ostatnie 5 wiadomości z pełną treścią | liczba nieprzeczytanych |
| `sensor.librus_terminarz` | Nadchodzące wpisy terminarza (sprawdziany, dni wolne, wycieczki…) z opisem i nauczycielem | liczba wpisów |
| `sensor.librus_zadania_domowe` | Zadania domowe z terminem w najbliższych 30 dniach | liczba zadań |
| `sensor.librus_plan_dzis` | Plan na dziś (do końca ostatniej lekcji, potem najbliższy dzień z lekcjami); atrybuty `date`, `lessons` (numer, godziny, przedmiot, sala, tag, temat) | liczba lekcji, które się odbywają |
| `sensor.librus_plan_jutro` | Następny dzień z lekcjami po „dziś” (w piątek poniedziałek); te same atrybuty | liczba lekcji |
| `sensor.librus_nastepna_lekcja` | Trwająca albo najbliższa lekcja (bez odwołanych i dni wolnych); atrybuty `starts_at`, `ends_at`, `in_progress`, `room`, `lesson_number`, `date`, `tag` | przedmiot |
| `sensor.librus_uwagi` | Uwagi (pozytywne, negatywne, neutralne) z treścią, kategorią i nauczycielem; atrybuty `positive` / `negative` / `neutral`, `latest` | liczba uwag |
| `sensor.librus_<przedmiot>` | Oceny z danego przedmiotu (np. `sensor.librus_matematyka`) | lista ocen: "4, 3+, 5" |
| `sensor.librus_srednia_<przedmiot>` | **Średnia** z danego przedmiotu (np. `sensor.librus_srednia_matematyka`) | float (wykres 📈) |

**Średnie.** Sensory przedmiotów (`sensor.librus_<przedmiot>` i `sensor.librus_srednia_<przedmiot>`) mają atrybuty `average_percent` (średnia z ocen punktowych/procentowych, osobno od skali 1–6 — stan sensora to tylko skala 1–6) oraz `librus_average` (średnia policzona przez sam Librus dla bieżącego semestru; `null`, gdy szkoła jej nie pokazuje). `sensor.librus_srednia_ocen` ma `average_percent` dla wszystkich przedmiotów.

**Duże listy w atrybutach.** Listy (`grade_details`, `absences`, `lates`, `announcements`, `homework`, `events`, `lessons`, `messages`, `notes`, `entries` i podobne) są pełne w bieżącym stanie encji, więc karty i szablony widzą wszystkie pozycje, ale **nie są zapisywane w historii** (recorder HA ma limit 16 KB na stan, dlatego te atrybuty są z niego wyłączone). Wykres historii i logbook pokazują tylko liczniki i małe atrybuty; terminarz, plan, frekwencję, oceny i zadania z datami pokazują też kalendarze integracji. Flaga `*_truncated` normalnie jest `false` (przycinanie tylko dla patologicznie dużych list).

Sensory planu przeliczają się na granicach lekcji (bez zapytań do Librusa). Godziny z Librusa to czas polski; `starts_at`/`ends_at` są podawane w strefie HA. Atrybut `days_ahead` mówi, ile dni dzieli od dziś (0 = dziś) — „dziś” po ostatniej lekcji pokazuje już następny dzień z lekcjami, więc automatyzacje „tylko dziś” (np. w dni wolne) powinny sprawdzać `days_ahead == 0`. Minuty do rozpoczęcia lub do końca trwającej lekcji (nigdy ujemne):

```jinja
{% set s = states.sensor.librus_nastepna_lekcja %}
{% if s and s.attributes.starts_at %}
  {% set target = s.attributes.ends_at if s.attributes.in_progress else s.attributes.starts_at %}
  {{ [((as_datetime(target) - now()).total_seconds() // 60) | int, 0] | max }} min
{% endif %}
```

Sensory średnich mają `state_class: measurement` — HA automatycznie rysuje dla nich wykres historyczny po kliknięciu w encję.

## 📦 Instalacja

### Opcja 1: HACS (Zalecana)

Kliknij poniższy przycisk, aby automatycznie dodać repozytorium do HACS z właściwą kategorią:

[![Otwórz w HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=LukMaverick&repository=LibrusSynergiaHA&category=integration)

Lub ręcznie:

1. Otwórz HACS w Home Assistant
2. Kliknij trzy kropki (⋮) w prawym górnym rogu
3. Wybierz **"Custom repositories"**
4. W polu URL wpisz dokładnie: `https://github.com/LukMaverick/LibrusSynergiaHA`  
   ⚠️ **Bez `.git` na końcu!**
5. W polu **Category** wybierz: **`Integration`**  
   ⚠️ **NIE wybieraj "AppDaemon", "Plugin" ani żadnej innej opcji!**
6. Kliknij **ADD**
7. Znajdź **"Librus Synergia HA"** na liście i zainstaluj
8. Restartuj Home Assistant

> **Uwaga:** Błąd *"is not a valid app repository"* pojawia się, gdy w kroku 5 zostanie wybrana nieprawidłowa kategoria (np. "AppDaemon"). Upewnij się, że wybrano **Integration**.

### Opcja 2: Instalacja manualna

1. Skopiuj folder `custom_components/librus_apix` do `config/custom_components/`
2. Restartuj Home Assistant
3. Idź do Konfiguracja > Integracje > Dodaj integrację
4. Wyszukaj "Librus APIX"

## ⚙️ Konfiguracja

1. W Home Assistant: **Konfiguracja** > **Integracje** > **Dodaj integrację**
2. Wyszukaj **"Librus APIX"**  
3. Podaj swoje dane logowania do Librus Synergia:
   - **Login/Username**: Twój login do Librus
   - **Hasło**: Twoje hasło do Librus
4. Kliknij **"Prześlij"**

## 🔧 Środowisko testowe

Projekt zawiera local środowisko testowe z Docker:

```bash
# Uruchom środowisko testowe
docker-compose up -d

# Home Assistant dostępny pod: http://localhost:8123
# Code Server dostępny pod: http://localhost:8443 (hasło: homeassistant)
```

## 📊 Przykładowe karty Lovelace

### Karta ocen i średnich
```yaml
type: entities
title: "📚 Oceny Librus"
entities:
  - entity: sensor.librus_srednia_ocen
    name: "Globalna średnia"
  - entity: sensor.librus_oceny
    name: "Liczba ocen"
  - entity: sensor.librus_szczesliwy_numerek
    name: "Szczęśliwy numerek"
```

### Karta wiadomości (Mushroom)

> **Wymagane:** [Mushroom Cards](https://github.com/piitaya/lovelace-mushroom) zainstalowane przez HACS.

#### Jak znaleźć nazwę swojej encji?
1. Idź do **Developer Tools → States**
2. Wyszukaj `wiadomosci`
3. Skopiuj pełną nazwę encji (np. `sensor.wiadomosci`)
4. Zamień `sensor.wiadomosci` poniżej na swoją nazwę

```yaml
type: vertical-stack
cards:
  - type: custom:mushroom-title-card
    title: 📬 Wiadomości Librus
    subtitle: >
      {% set n = state_attr('sensor.wiadomosci', 'liczba_nieprzeczytanych') %}
      {% if n > 0 %}{{ n }} nieprzeczytanych{% else %}Wszystkie przeczytane{% endif %}

  - type: custom:mushroom-template-card
    primary: >
      {{ state_attr('sensor.wiadomosci', 'wiadomosci')[0].temat | default('brak') }}
    secondary: >
      {{ state_attr('sensor.wiadomosci', 'wiadomosci')[0].nadawca | default('') }}
      · {{ state_attr('sensor.wiadomosci', 'wiadomosci')[0].data | default('') }}
    icon: mdi:message-text
    icon_color: >
      {% if state_attr('sensor.wiadomosci', 'wiadomosci')[0].nieprzeczytana %}red{% else %}grey{% endif %}
    badge_icon: >
      {% if state_attr('sensor.wiadomosci', 'wiadomosci')[0].ma_zalacznik %}mdi:paperclip{% endif %}

  - type: custom:mushroom-template-card
    primary: >
      {{ state_attr('sensor.wiadomosci', 'wiadomosci')[1].temat | default('brak') }}
    secondary: >
      {{ state_attr('sensor.wiadomosci', 'wiadomosci')[1].nadawca | default('') }}
      · {{ state_attr('sensor.wiadomosci', 'wiadomosci')[1].data | default('') }}
    icon: mdi:message-text
    icon_color: >
      {% if state_attr('sensor.wiadomosci', 'wiadomosci')[1].nieprzeczytana %}red{% else %}grey{% endif %}
    badge_icon: >
      {% if state_attr('sensor.wiadomosci', 'wiadomosci')[1].ma_zalacznik %}mdi:paperclip{% endif %}

  - type: custom:mushroom-template-card
    primary: >
      {{ state_attr('sensor.wiadomosci', 'wiadomosci')[2].temat | default('brak') }}
    secondary: >
      {{ state_attr('sensor.wiadomosci', 'wiadomosci')[2].nadawca | default('') }}
      · {{ state_attr('sensor.wiadomosci', 'wiadomosci')[2].data | default('') }}
    icon: mdi:message-text
    icon_color: >
      {% if state_attr('sensor.wiadomosci', 'wiadomosci')[2].nieprzeczytana %}red{% else %}grey{% endif %}
    badge_icon: >
      {% if state_attr('sensor.wiadomosci', 'wiadomosci')[2].ma_zalacznik %}mdi:paperclip{% endif %}

  - type: custom:mushroom-template-card
    primary: >
      {{ state_attr('sensor.wiadomosci', 'wiadomosci')[3].temat | default('brak') }}
    secondary: >
      {{ state_attr('sensor.wiadomosci', 'wiadomosci')[3].nadawca | default('') }}
      · {{ state_attr('sensor.wiadomosci', 'wiadomosci')[3].data | default('') }}
    icon: mdi:message-text
    icon_color: >
      {% if state_attr('sensor.wiadomosci', 'wiadomosci')[3].nieprzeczytana %}red{% else %}grey{% endif %}
    badge_icon: >
      {% if state_attr('sensor.wiadomosci', 'wiadomosci')[3].ma_zalacznik %}mdi:paperclip{% endif %}

  - type: custom:mushroom-template-card
    primary: >
      {{ state_attr('sensor.wiadomosci', 'wiadomosci')[4].temat | default('brak') }}
    secondary: >
      {{ state_attr('sensor.wiadomosci', 'wiadomosci')[4].nadawca | default('') }}
      · {{ state_attr('sensor.wiadomosci', 'wiadomosci')[4].data | default('') }}
    icon: mdi:message-text
    icon_color: >
      {% if state_attr('sensor.wiadomosci', 'wiadomosci')[4].nieprzeczytana %}red{% else %}grey{% endif %}
    badge_icon: >
      {% if state_attr('sensor.wiadomosci', 'wiadomosci')[4].ma_zalacznik %}mdi:paperclip{% endif %}
```

Legenda ikon:
- 🔴 czerwona = nieprzeczytana
- ⚫ szara = przeczytana
- 📎 badge = ma załącznik

### Karta sprawdzianów i lektur (`librus-schedule-card`)

Karta dostarczana z integracją (rejestruje się sama). Pokazuje nadchodzące sprawdziany i kartkówki z liczbą dni do terminu (czerwone: dziś/jutro, pomarańczowe: do 3 dni) oraz lektury z terminarza. Lektury nie mają w Librusie własnej kategorii — integracja rozpoznaje je po słowie „lektur” w tytule lub opisie wpisu (`event_type: reading`).

Sekcja **„Zmiany i wydarzenia”** (pojawia się tylko, gdy w terminarzu są takie wpisy; `show_notices: false` ją wyłącza) pokazuje nadchodzące odwołania, zastępstwa, przesunięcia, wycieczki i zebrania z ikonami jak w tagach kalendarza.

```yaml
type: custom:librus-schedule-card
entity: sensor.librus_<dziecko>_terminarz
# title: Sprawdziany i lektury
# show_exams: true
# show_readings: true
# show_notices: true
```

**Typy wpisów terminarza** (`event_type` w sensorze terminarza i zdarzeniu `new_schedule_event`; w kalendarzu jako tag w summary): `exam`/`quiz`/`class_test`/`assessment`/`essay_test`/`test` (sprawdziany, `is_exam: true`), `day_off` `[WOLNE]`, `teacher_absence`, `cancelled` `[ODWOLANE]` (np. „Kartkówka odwołana” — to już nie sprawdzian), `substitution` `[ZASTEPSTWO]`, `lesson_shift` `[PRZESUNIECIE]`, `trip` `[WYCIECZKA]`, `parent_meeting` `[ZEBRANIE]`, `reading` `[LEKTURA]`, `other`. Wpis terminarza ma też `hour`/`hour_to` (godziny od–do) i `link` (np. spotkanie online); pole `subject` zadań domowych to przedmiot, a temat zadania jest w `topic`.

### Karta terminarza (wszystkie wpisy)

> Znajdź nazwę encji w **Developer Tools → States** (szukaj `terminarz`).

```yaml
type: markdown
title: 📅 Terminarz
content: |
  {% set events = state_attr('sensor.librus_imie_nazwisko_terminarz', 'events') %}
  {% if events %}
  | Data | Dzień | Typ | Przedmiot | Opis |
  |------|-------|-----|-----------|------|
  {% for e in events %}| **{{ e.date }}** | {{ e.weekday }} | {{ e.title }} | {{ e.subject }} | {{ e.description }} |
  {% endfor %}
  {% else %}Brak nadchodzących wpisów.{% endif %}
```

### Karta sprawdzianów i kartkówek (bez dni wolnych)

```yaml
type: markdown
title: 📝 Sprawdziany i kartkówki
content: |
  {% set exams = state_attr('sensor.librus_imie_nazwisko_terminarz', 'events')
     | selectattr('is_exam') | list %}
  {% if exams %}
  | Data | Za ile dni | Typ | Przedmiot | Opis |
  |------|------------|-----|-----------|------|
  {% for e in exams %}| **{{ e.date }}** ({{ e.weekday }}) | {{ e.days_until }} | {{ e.title }} | {{ e.subject }} | {{ e.description }} |
  {% endfor %}
  {% else %}Brak zapowiedzianych sprawdzianów.{% endif %}
```

### Karta zadań domowych

```yaml
type: markdown
title: 📚 Zadania domowe
content: |
  {% set hw = state_attr('sensor.librus_imie_nazwisko_zadania_domowe', 'homework') %}
  {% if hw %}
  | Termin | Przedmiot | Kategoria | Temat |
  |--------|-----------|-----------|-------|
  {% for h in hw %}| **{{ h.due_date or '?' }}** | {{ h.subject }} | {{ h.category }} | {{ h.topic }} |
  {% endfor %}
  {% else %}Brak zadań domowych.{% endif %}
```

Te same dane są w kalendarzach `calendar.librus_imie_nazwisko_terminarz` i
`calendar.librus_imie_nazwisko_zadania_domowe`: w pełnej wersji, bez przycinania listy do limitu atrybutów.

**Treść zadań.** Integracja czyta listę zadań od nauczycieli z gateway API Librusa (`HomeWorkAssignments`, tylko lista — bez otwierania szczegółów zadania) i dokłada pole `content` (w atrybutach sensora do 300 znaków, `content_truncated: true` gdy przycięte; pełna treść w opisie wydarzenia kalendarza i do 500 znaków w zdarzeniu `new_homework`). Pole `source` mówi, skąd jest pozycja (`gateway` albo `html`). Konto bez tego modułu (np. konto rodzica) działa jak dotąd na samej liście HTML. W logu debug (`custom_components.librus_apix: debug`) jest linia „Homework gateway: matched=… unread=…” — same liczniki, bez treści.

### Wykres średniej z przedmiotu (Gauge)
```yaml
type: gauge
entity: sensor.librus_srednia_matematyka
name: "Matematyka - średnia"
min: 1
max: 6
severity:
  green: 4.5
  yellow: 3
  red: 0
```

## 🔔 Automatyzacje powiadomień na telefon

Integracja wysyła zdarzenia Home Assistant gdy pojawi się nowa wiadomość lub ocena.
Zdarzenia są wykrywane przy każdym odświeżeniu (co 2h). Pierwsze uruchomienie tylko zapamiętuje stan — **nie wysyła duplikatów**.

> **Test bez czekania:** Idź do **Developer Tools → Events**, Event type: `librus_apix_nowa_wiadomosc`, Event data jak poniżej i kliknij **Fire Event**.

### 📬 Powiadomienie o nowej wiadomości

Zdarzenie: `librus_apix_nowa_wiadomosc`  
Dostępne dane: `nadawca`, `temat`, `data`, `ma_zalacznik`

> **Uwaga:** Treść wiadomości nie jest pobierana celowo — aby nie oznaczać wiadomości jako przeczytanych w Librusie.

```yaml
automation:
  - alias: "Librus - nowa wiadomosc"
    trigger:
      - platform: event
        event_type: librus_apix_nowa_wiadomosc
    action:
      - service: notify.mobile_app_NAZWA_TWOJEGO_TELEFONU
        data:
          title: "📬 Librus: nowa wiadomość"
          message: >-
            {% set msg = state_attr('sensor.librus_IMIE_NAZWISKO_wiadomosci', 'wiadomosci')
               | selectattr('nieprzeczytana', 'equalto', true) | list | first | default({}) %}
            Od: {{ msg.nadawca | default('nieznany') }}
            Temat: {{ msg.temat | default('brak') }}
```

> **Uwaga:** Zamień `sensor.librus_IMIE_NAZWISKO_wiadomosci` na nazwę swojego sensora widoczną w Developer Tools → States.

### 📝 Powiadomienie o nowej ocenie

Zdarzenie: `librus_apix_nowa_ocena`  
Dostępne dane: `przedmiot`, `ocena`, `data`, `kategoria`, `nauczyciel`

```yaml
automation:
  - alias: "Librus - nowa ocena"
    trigger:
      platform: event
      event_type: librus_apix_nowa_ocena
    action:
      - service: notify.mobile_app_NAZWA_TWOJEGO_TELEFONU
        data:
          title: "🎓 Librus: nowa ocena {{ trigger.event.data.ocena }}"
          message: >-
            {{ trigger.event.data.przedmiot }}
            Ocena: {{ trigger.event.data.ocena }}
            Kategoria: {{ trigger.event.data.kategoria }}
            Nauczyciel: {{ trigger.event.data.nauczyciel }}
```

### ⚠️ Powiadomienie o nowej uwadze

Encja zdarzenia `event.librus_<dziecko>_nowa_uwaga` zmienia stan przy każdej nowej uwadze; atrybuty: `date`, `text`, `kind` (`positive` / `negative` / `neutral`), `category`, `teacher`.

```yaml
automation:
  - alias: "Librus - nowa uwaga"
    trigger:
      - platform: state
        entity_id: event.librus_imie_nazwisko_nowa_uwaga
    action:
      - service: notify.mobile_app_NAZWA_TWOJEGO_TELEFONU
        data:
          title: >-
            {{ {'positive': '👍', 'negative': '⚠️'}.get(trigger.to_state.attributes.kind, 'ℹ️') }}
            Uwaga: {{ trigger.to_state.attributes.category }}
          message: >-
            {{ trigger.to_state.attributes.text }}
            ({{ trigger.to_state.attributes.teacher }})
```

### 🔁 Kilka zdarzeń w jednym odświeżeniu

Gdy w jednym cyklu pojawi się kilka nowych ocen, nieobecności itd., encja `event.*` zmienia stan **raz na każdy element** (do 10 na klucz, starsze ponad limit są odrzucane z ostrzeżeniem w logu). Automatyzacja reagująca na stan uruchomi się więc kilka razy pod rząd — ustaw jej `mode: queued`, żeby żadne uruchomienie nie zostało pominięte:

```yaml
automation:
  - alias: "Librus - nowa ocena"
    mode: queued
    max: 10
    trigger:
      - platform: state
        entity_id: event.librus_imie_nazwisko_nowa_ocena
    action: []
```

Każdy element ma inny stan encji (znacznik czasu, kolejne zdarzenia dzieli kilka ms), więc działają też wyzwalacze `to:`/`from:` i `not_from:`, a kolejność jest od najstarszego do najnowszego.

Nowe zdarzenia:

- `new_absence` ma dodatkowo `change` (`new` / `justified` / `changed`) i `previous` (poprzedni symbol, np. `nb`). Usprawiedliwienie nieobecności (`nb` → `u`) to to samo zdarzenie z `change: justified`; zwolnienie (`zw`) też je wywołuje.
- `new_timetable_change` — zastępstwo, odwołanie lub przesunięcie lekcji (jedno zdarzenie na lekcję) albo dzień wolny (jedno na dzień). Atrybuty: `date`, `lesson_number`, `subject`, `time_from`, `kind` (`substitution` / `cancelled` / `lesson_shift` / `day_off`), `info`.
- `new_grade` ma też `comment` (komentarz nauczyciela).

> **Gdzie znaleźć nazwę telefonu?** HA → Settings → Devices & Services → Mobile App → nazwa urządzenia (np. `notify.mobile_app_samsung_galaxy_s24`)

## 🛠️ Rozwój

### Wymagania
- Python 3.9+
- Home Assistant 2023.1+
- librus-apix library

### Setup środowiska deweloperskiego
```bash
# Klonuj repozytorium
git clone https://github.com/twoje-username/librus-ha-integration
cd librus-ha-integration

# Uruchom środowisko testowe
docker-compose up -d

# Edytuj kod w Code Server (http://localhost:8443)
```

### Uruchomienie testów
```bash
pytest tests/
```

## 📝 Logi

Aby włączyć szczegółowe logi, dodaj do `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.librus_apix: debug
```

## ⚠️ Bezpieczeństwo

- **Nie udostępniaj swoich danych logowania!**  
- Dane są przechowywane lokalnie w Home Assistant
- Komunikacja z Librus odbywa się przez bezpieczne API
- Hasła są zaszyfrowane w konfiguracji

## 🐛 Zgłaszanie błędów

Jeśli znajdziesz błąd:

1. Włącz logi debug (patrz wyżej)
2. Skopiuj logi z błędem
3. Utwórz issue na GitHub z:
   - Opisem problemu
   - Krokami do reprodukcji
   - Logami (usuń dane osobowe!)

## 📄 Licencja

MIT License - patrz [LICENSE](LICENSE)

## 🤝 Wkład

Pull requesty są mile widziane! Sprawdź [CONTRIBUTING.md](CONTRIBUTING.md)

### 🙏 Podziękowania

Specjalne podziękowania dla **KB** za wsparcie i pomoc w rozwoju projektu.

## 👨‍💻 Autor

Stworzono na bazie biblioteki [librus-apix](https://github.com/RustySnek/librus-apix)

---

**⭐ Jeśli podoba Ci się projekt, zostaw gwiazdkę na GitHub!**

## ☕ Wesprzyj projekt

Jeśli integracja jest dla Ciebie przydatna, możesz postawić kawę 😊

[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20A%20Coffee-ffdd00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/LukMaverick)