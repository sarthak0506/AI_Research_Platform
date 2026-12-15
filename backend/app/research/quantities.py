"""Numbers in claims and evidence, normalised for comparison (spec §5.4 check 4).

``parse_quantities`` reads every number in a text as a ``Quantity``:

- digits with Western (``1,234,567``) or Indian (``12,34,567``) grouping and a decimal part;
- scale words multiply: thousand/k 1e3 (``k`` only when glued: ``50k``), lakh/lac 1e5,
  million/mn 1e6, crore/cr 1e7, billion/bn 1e9, trillion 1e12; two may combine
  (``1.5 lakh crore`` = 1.5e12);
- ``%``, ``percent`` and ``per cent`` set ``is_percent`` (``percentage points`` do not);
- currency markers before (``₹``, ``Rs``, ``Rs.``, ``INR``, ``$``, ``US$``, ``USD``) or after
  (``rupees``, ``dollars``, ``INR``, ``USD``) set ``unit`` to ``"INR"`` or ``"USD"``
  (a bare ``$`` is read as USD).

Builder's calls: a number glued to a preceding letter or dot (``Q3``, ``x86``, ``v1.2.3``'s
tail) or followed by a letter (``1st``, ``50km``) is not a quantity, except that ``FY``/``CY``
prefixes are split off (``FY2025`` is the year 2025; ``FY25`` is just 25). Signs are ignored:
direction words carry the sign in prose. A *year* is a bare four-digit integer from 1900 to
2100 with no grouping, scale, unit or percent sign.

``numbers_consistent``: every number in the claim must match some number in the quotes.
Percentages only match percentages; two different currency units never match, but a number
without a unit matches any unit (the unit is often stated once per sentence); a year on either
side must be equal exactly; other values match within ``rel_tol`` (relative to the larger).
"""

import math
import re
import unicodedata
from dataclasses import dataclass

_SCALES = {
    "k": 1e3,
    "thousand": 1e3,
    "lakh": 1e5,
    "lakhs": 1e5,
    "lac": 1e5,
    "lacs": 1e5,
    "million": 1e6,
    "mn": 1e6,
    "crore": 1e7,
    "crores": 1e7,
    "cr": 1e7,
    "billion": 1e9,
    "bn": 1e9,
    "trillion": 1e12,
}
_CURRENCIES = {
    "₹": "INR",
    "rs": "INR",
    "rs.": "INR",
    "inr": "INR",
    "rupee": "INR",
    "rupees": "INR",
    "$": "USD",
    "us$": "USD",
    "usd": "USD",
    "dollar": "USD",
    "dollars": "USD",
}
_FISCAL_PREFIX = re.compile(r"\b(FY|CY)(?=\d)", re.IGNORECASE)
_NUMBER = re.compile(
    r"""
    (?<![\w.])
    (?:(?P<pre>₹|rs\.?|inr|us\$|usd|\$)\s*)?
    (?P<num>
        \d{1,3}(?:,\d{3})+(?:\.\d+)?          # 1,234,567.8
      | \d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?    # 12,34,567.8
      | \d+(?:\.\d+)?                         # 1234567.8
    )
    (?!\d)
    (?P<scale>(?:\s*(?:lakhs?|lacs?|crores?|cr|thousand|million|mn|billion|bn|trillion)\b|k\b){0,2})
    (?:\s*(?P<pct>%|per\s?cent\b|percent\b))?
    (?:\s*(?P<post>rupees?|dollars?|inr|usd)\b)?
    (?![^\W\d_])
    """,
    re.IGNORECASE | re.VERBOSE,
)
_YEAR_RANGE = (1900, 2100)


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str | None
    is_percent: bool


@dataclass(frozen=True)
class NumberToken:
    quantity: Quantity
    is_year: bool


def scan_numbers(text: str) -> list[NumberToken]:
    """Every number in ``text`` in order, normalised, with a flag for stand-alone years."""
    text = _FISCAL_PREFIX.sub(r"\1 ", unicodedata.normalize("NFKC", text))
    tokens: list[NumberToken] = []
    for match in _NUMBER.finditer(text):
        digits = match["num"].replace(",", "")
        value = float(digits)
        for word in re.findall(r"[a-z]+", match["scale"].lower()):
            value *= _SCALES[word]
        currency = match["pre"] or match["post"]
        unit = _CURRENCIES[currency.lower()] if currency else None
        is_percent = match["pct"] is not None
        is_year = (
            unit is None
            and not is_percent
            and not match["scale"]
            and len(match["num"]) == 4
            and digits.isdigit()
            and _YEAR_RANGE[0] <= value <= _YEAR_RANGE[1]
        )
        tokens.append(NumberToken(Quantity(value, unit, is_percent), is_year))
    return tokens


def parse_quantities(text: str) -> list[Quantity]:
    """Every number in ``text`` in order, normalised (see the module docstring)."""
    return [token.quantity for token in scan_numbers(text)]


def units_compatible(a: Quantity, b: Quantity) -> bool:
    """Same kind of number: both or neither percent, and no two different currencies."""
    if a.is_percent != b.is_percent:
        return False
    return a.unit is None or b.unit is None or a.unit == b.unit


def _matches(claim: NumberToken, evidence: NumberToken, rel_tol: float) -> bool:
    if not units_compatible(claim.quantity, evidence.quantity):
        return False
    if claim.is_year or evidence.is_year:
        return claim.quantity.value == evidence.quantity.value
    return math.isclose(claim.quantity.value, evidence.quantity.value, rel_tol=rel_tol)


def numbers_consistent(claim: str, quotes: list[str], rel_tol: float = 0.02) -> bool:
    """True when every number in ``claim`` matches a number in one of ``quotes``."""
    evidence = [token for quote in quotes for token in scan_numbers(quote)]
    return all(
        any(_matches(token, found, rel_tol) for found in evidence) for token in scan_numbers(claim)
    )


def matched_numbers(claim: str, quotes: list[str], rel_tol: float = 0.02) -> tuple[int, int]:
    """(numbers in ``claim`` that match a number in ``quotes``, numbers in ``claim``)."""
    evidence = [token for quote in quotes for token in scan_numbers(quote)]
    tokens = scan_numbers(claim)
    matched = sum(1 for t in tokens if any(_matches(t, found, rel_tol) for found in evidence))
    return matched, len(tokens)
