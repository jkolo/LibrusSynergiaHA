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
_NUMBER = r"\d+(?:[.,]\d+)?"
_PERCENT_RE = re.compile(rf"^({_NUMBER})\s*%$")
_FRACTION_RE = re.compile(rf"^({_NUMBER})\s*/\s*({_NUMBER})$")
_INTEGER_RE = re.compile(r"^\d+$")

_MODIFIERS = {"+": 0.5, "-": -0.25, "=": 0.0, "": 0.0}


def _number(text: str) -> float:
    return float(text.replace(",", "."))


def parse_grade_value(
    grade: str | None, desc: Mapping[str, Any] | None = None
) -> tuple[float | None, float | None]:
    """Zwroc `(skala, procent)` oceny; nierozpoznana daje `(None, None)`.

    * skala 1-6: `+` dodaje 0,5, `-` odejmuje 0,25 (znak przed cyfra albo po);
      `0` i liczby spoza 1-6 nie sa ocenami w skali;
    * procent: `95%`, `14/20` (jako 70) i liczba calkowita > 6 (np. `100`);
    * `desc` — wpis oceny (slownik); ocena punktowa (`type == "points"`)
      z policzonym `percent` daje ten procent, a bez skali male liczby (1-6)
      nie sa ocena w skali.
    """
    text = str(grade or "").strip()
    if not text:
        return None, None

    is_point = isinstance(desc, Mapping) and desc.get("type") == "points"
    if is_point:
        percent = desc.get("percent")
        if isinstance(percent, (int, float)):
            return None, float(percent)

    if not is_point and (match := _SCALE_RE.match(text)):
        prefix, digit_after_prefix, digit, suffix = match.groups()
        base = float(digit_after_prefix or digit)
        return base + _MODIFIERS[prefix or suffix or ""], None

    if match := _PERCENT_RE.match(text):
        return None, _number(match.group(1))
    if match := _FRACTION_RE.match(text):
        denominator = _number(match.group(2))
        if denominator <= 0:
            return None, None
        return None, _number(match.group(1)) * 100 / denominator
    if _INTEGER_RE.match(text) and int(text) > 6:
        return None, float(int(text))
    return None, None
