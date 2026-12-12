"""Wartosc oceny z jej zapisu: skala 1-6 albo wynik procentowy/punktowy.

Jedno miejsce prawdy dla pola `value`, sredniej z ocen 1-6 i sredniej
procentowej — wczesniej `value` i srednia czytaly tylko pierwszy znak oceny
(`+5` wychodzilo jako 5, a `68` jako 6).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

# "5", "4+", "3-", "4=" albo znak przed cyfra ("+5", "-5"); "=" nie zmienia wartosci.
_SCALE_RE = re.compile(r"^(?:([+-])([1-6])|([1-6])([+\-=]?))$")
# Ulamek dziesietny w skali: "4,5", "4.25".
_DECIMAL_SCALE_RE = re.compile(r"^[1-6][.,]\d+$")
_NUMBER = r"\d+(?:[.,]\d+)?"
_NUMBER_RE = re.compile(rf"^{_NUMBER}$")
_PERCENT_RE = re.compile(rf"^({_NUMBER})\s*%$")
_FRACTION_RE = re.compile(rf"^({_NUMBER})\s*/\s*({_NUMBER})$")
_INTEGER_RE = re.compile(r"^\d+$")
# Zakres punktow w kategorii oceny: "kartkowka (0-20)".
POINT_RANGE_RE = re.compile(r"\(\s*\d+\s*-\s*(\d+)\s*\)\s*$")

_MODIFIERS = {"+": 0.5, "-": -0.25, "=": 0.0, "": 0.0}


def _number(text: str) -> float:
    return float(text.replace(",", "."))


def _clamp(scale: float) -> float:
    return min(6.0, max(1.0, scale))


def parse_grade_value(
    grade: str | None, desc: Mapping[str, Any] | None = None
) -> tuple[float | None, float | None]:
    """Zwroc `(skala, procent)` oceny; nierozpoznana daje `(None, None)`.

    * skala 1-6: `+` dodaje 0,5, `-` odejmuje 0,25 (znak przed cyfra albo po),
      ulamki dziesietne (`4,5`) i `a/(a+1)` w skali 1-6 (`4/5` = 4,5); wynik
      zawsze mieści sie w [1, 6] (`6+` = 6). `0` i liczby spoza 1-6 nie sa
      ocenami w skali;
    * procent: `95%`, `14/20` (jako 70) i liczba calkowita > 6 (np. `100`);
    * `desc` — wpis oceny (slownik): ocena punktowa (`type == "points"`)
      daje swoj policzony `percent` (bez niego nic — surowych punktow nie
      czytamy jako procentow), a kategoria z zakresem punktow ("kartkowka
      (0-10)") zamienia liczbe na procent z tego zakresu.
    """
    text = str(grade or "").strip()
    if not text:
        return None, None

    if isinstance(desc, Mapping) and desc.get("type") == "points":
        percent = desc.get("percent")
        if isinstance(percent, (int, float)):
            return None, float(percent)
        return None, None

    if isinstance(desc, Mapping) and _NUMBER_RE.match(text):
        range_match = POINT_RANGE_RE.search(str(desc.get("category") or ""))
        if range_match and int(range_match.group(1)) > 0:
            return None, _number(text) * 100 / int(range_match.group(1))

    if match := _SCALE_RE.match(text):
        prefix, digit_after_prefix, digit, suffix = match.groups()
        base = float(digit_after_prefix or digit)
        return _clamp(base + _MODIFIERS[prefix or suffix or ""]), None
    if _DECIMAL_SCALE_RE.match(text):
        return _clamp(_number(text)), None

    if match := _PERCENT_RE.match(text):
        return None, _number(match.group(1))
    if match := _FRACTION_RE.match(text):
        numerator, denominator = _number(match.group(1)), _number(match.group(2))
        if denominator <= 0:
            return None, None
        if (
            1 <= numerator <= 6
            and 1 <= denominator <= 6
            and numerator.is_integer()
            and denominator == numerator + 1
        ):
            return numerator + 0.5, None
        return None, numerator * 100 / denominator
    if _INTEGER_RE.match(text) and int(text) > 6:
        return None, float(int(text))
    return None, None
