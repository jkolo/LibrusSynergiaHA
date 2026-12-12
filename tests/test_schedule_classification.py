"""Klasyfikacja wpisow terminarza (`event_type`).

Przypadki z forka procaktomasz (tests/test_rodzaj_zdarzenia.py, #17, #53) oraz
z upstreamu LukMaverick#21 (terminarz_typy.json); tytuly w formacie z Librusa.
"""

from __future__ import annotations

import pytest

from custom_components.librus_apix.schedule_types import (
    EXAM_TYPES,
    classify_event,
    is_day_off_type,
)

URL = "terminarz/szczegoly/1"
URL_OFF = "terminarz/szczegoly_wolne/1"


@pytest.mark.parametrize(
    ("title", "subject", "href", "expected"),
    [
        # sprawdziany
        ("Sprawdzian", "Matematyka", URL, "exam"),
        ("Kartkówka", "Język polski", URL, "quiz"),
        ("KARTKÓWKA Z LEKTURY", "", URL, "quiz"),
        ("Praca klasowa", "Historia", URL, "class_test"),
        ("Klasówka", "Fizyka", URL, "class_test"),
        ("Praca kontrolna", "Chemia", URL, "assessment"),
        ("Wypracowanie klasowe", "Język polski", URL, "essay_test"),
        ("Test diagnostyczny", "Angielski", URL, "test"),
        ("Sprawdzian z lektury", "Język polski", URL, "exam"),
        # "test" tylko jako slowo
        ("Latest news", "Informatyka", URL, "other"),
        ("Testowanie sprzętu", "Informatyka", URL, "other"),
        # odwolane nie sa alarmem o sprawdzianie
        ("Kartkówka odwołana", "Biologia", URL, "cancelled"),
        ("Lekcja odwołana", "Wychowanie fizyczne", URL, "cancelled"),
        ("Sprawdzian odwołany", "Matematyka", URL, "cancelled"),
        ("Odwołane zajęcia na lekcji nr: 3", "", "", "cancelled"),
        # zastepstwa i przesuniecia
        ("Zastępstwo z Nowak Jan na lekcji nr: 2 (Matematyka)", "Matematyka", "", "substitution"),
        ("Jan Nowak na lekcji nr: 6 (Wychowanie fizyczne)", "Wychowanie fizyczne", "", "substitution"),
        ("Przesunięcie z Nowak Jan na lekcji nr: 7 (Historia)", "Historia", "", "lesson_shift"),
        # dni wolne
        ("Święto Niepodległości: SP", "Święto Niepodległości: SP", URL_OFF, "day_off"),
        ("Dzień wolny od zajęć dydaktycznych", "", URL, "day_off"),
        ("Dzień dyrektorski", "", URL, "day_off"),
        ("Ferie zimowe", "", URL, "day_off"),
        ("Przerwa świąteczna", "", URL, "day_off"),
        ("Dzień Edukacji Narodowej - wolny od zajęć dydaktycznych: SP 110", "", URL_OFF, "day_off"),
        ("Egzamin ósmoklasisty - dzień wolny", "", URL, "day_off"),
        # nieobecnosc nauczyciela przed dniem wolnym (link jak dzien wolny)
        ("Nauczyciel: wakat matematyka", "Nieobecność:", URL_OFF, "teacher_absence"),
        # wycieczki, zebrania
        ("Wycieczka klasowa do muzeum", "", URL, "trip"),
        ("Wyjście do kina", "", URL, "trip"),
        ("Zebranie z rodzicami", "", URL, "parent_meeting"),
        ("Wywiadówka", "", URL, "parent_meeting"),
        # frazy, nie rdzenie: zwykle wpisy ze slowami dni wolnych
        ("Sprawdzian dyrektorski", "Matematyka", URL, "exam"),
        ("Test dyrektorski", "Angielski", URL, "test"),
        ("Lektura na ferie", "Język polski", URL, "reading"),
        ("Pogadanka: bezpieczne ferie", "", URL, "other"),
        ("Diagnoza przed przerwą świąteczną", "", URL, "other"),
        ("Ferie letnie", "", URL, "day_off"),
        ("Przerwa świąteczna: SP", "", URL, "day_off"),
        # sprawdzian przesuniety dalej jest sprawdzianem; odwolany - nie
        ("Sprawdzian przesunięty z 10.12", "Matematyka", URL, "exam"),
        ("Kartkówka odwołana", "Matematyka", URL, "cancelled"),
        # reszta
        ("Rada pedagogiczna", "", URL, "other"),
        ("Konkurs szkolny", "", URL, "other"),
        ("", "", "", "other"),
    ],
)
def test_event_type(title, subject, href, expected):
    assert classify_event(title=title, subject=subject, href=href) == expected


def test_subject_is_part_of_the_haystack():
    assert classify_event(title="Inne.", subject="Kartkówka - język polski", href=URL) == "quiz"


def test_category_and_type_are_part_of_the_haystack():
    assert classify_event(title="Wpis", subject="m", category="Sprawdziany", type_="Sprawdzian", href=URL) == "exam"
    assert classify_event(title="Wpis", subject="m", category="Wycieczka szkolna", href=URL) == "trip"


def test_description_counts_only_for_readings():
    assert classify_event(
        title="Inne.", subject="język polski", description="Lektury - Katarynka.", href=URL
    ) == "reading"
    # Opis o sprawdzianie nie robi z wpisu sprawdzianu
    assert classify_event(
        title="Lekcja", subject="Matematyka", description="Powtórzenie przed sprawdzianem", href=URL
    ) == "other"


def test_exam_about_a_reading_stays_exam():
    assert classify_event(
        title="Sprawdzian", subject="język polski",
        description="Sprawdzian ze znajomości lektury", href=URL,
    ) == "exam"


def test_exam_types_and_day_off_helper():
    assert EXAM_TYPES == ("exam", "quiz", "class_test", "assessment", "essay_test", "test")
    assert is_day_off_type("day_off") is True
    assert is_day_off_type("teacher_absence") is False
    assert is_day_off_type("cancelled") is False
