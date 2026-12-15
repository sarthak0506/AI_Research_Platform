import pytest
from app.research.quantities import Quantity, numbers_consistent, parse_quantities, scan_numbers


def _values(text: str) -> list[tuple[float, str | None, bool]]:
    return [(q.value, q.unit, q.is_percent) for q in parse_quantities(text)]


def test_parse_lakh_and_crore() -> None:
    assert parse_quantities("2.5 lakh") == [Quantity(250000.0, None, False)]
    assert parse_quantities("3 crore") == [Quantity(30000000.0, None, False)]
    assert _values("12 lakhs and 4 lacs") == [(1.2e6, None, False), (4e5, None, False)]
    assert _values("Rs 450 cr") == [(4.5e9, "INR", False)]
    # "lakh crore" (1e12) is a standard Indian budget figure
    assert _values("₹1.5 lakh crore") == [(pytest.approx(1.5e12), "INR", False)]


def test_parse_western_scales() -> None:
    assert _values("50k users") == [(50_000.0, None, False)]
    assert _values("3.2 mn people") == [(pytest.approx(3.2e6), None, False)]
    assert _values("$1.1bn") == [(pytest.approx(1.1e9), "USD", False)]
    assert _values("2 thousand, 4 million, 5 billion, 1 trillion") == [
        (2e3, None, False),
        (4e6, None, False),
        (5e9, None, False),
        (1e12, None, False),
    ]
    assert _values("5 km and 3 kg") == [(5.0, None, False), (3.0, None, False)]
    assert _values("50K and 7 k") == [(50_000.0, None, False), (7.0, None, False)]
    assert scan_numbers("in 2023 K-pop sales")[0].is_year


def test_lakh_vs_million_mismatch() -> None:
    assert not numbers_consistent("2.5 million jobs were created", ["2.5 lakh jobs were created"])
    assert numbers_consistent("2.5 lakh jobs", ["about 250,000 jobs"])
    assert numbers_consistent("0.25 million jobs", ["2.5 lakh jobs"])


def test_percent_normalised() -> None:
    expected = [Quantity(40.0, None, True)]
    for text in ("40%", "40 %", "40 per cent", "40 percent", "40 Per Cent"):
        assert parse_quantities(text) == expected, text
    assert numbers_consistent("40 per cent of firms", ["40% of firms"])
    # percentages only match percentages
    assert not numbers_consistent("40% of firms", ["40 firms"])
    assert not numbers_consistent("40 firms", ["40% of firms"])
    # "percentage points" are not percentages
    assert parse_quantities("5 percentage points") == [Quantity(5.0, None, False)]


def test_indian_grouping() -> None:
    assert _values("12,34,567") == [(1234567.0, None, False)]
    assert _values("₹1,00,000") == [(100000.0, "INR", False)]
    assert _values("INR 2,50,00,000.50") == [(25000000.5, "INR", False)]
    assert _values("1,234,567") == [(1234567.0, None, False)]
    assert numbers_consistent("12,34,567 workers", ["1,234,567 workers"])
    assert numbers_consistent("12.3 lakh workers", ["12,34,567 workers"])  # within 2 %
    # a list is not a grouped number
    assert _values("1,2,3") == [(1.0, None, False), (2.0, None, False), (3.0, None, False)]


def test_year_exact() -> None:
    assert numbers_consistent("in 2023", ["data for 2023"])
    assert not numbers_consistent("in 2023", ["data for 2024"])  # within 2 %, but a year
    assert [t.is_year for t in scan_numbers("In 2023, 2,023 firms paid $2023")] == [
        True,
        False,
        False,
    ]
    assert not scan_numbers("2101 units")[0].is_year
    assert scan_numbers("FY 1900")[0].is_year
    assert numbers_consistent("FY2019-20 sales rose 12%", ["in 2019-20 sales grew by 12 per cent"])


def test_currency_units() -> None:
    assert _values("₹500 crore") == [(5e9, "INR", False)]
    assert _values("Rs. 20") == [(20.0, "INR", False)]
    assert _values("USD 3 billion") == [(3e9, "USD", False)]
    assert _values("US$ 3 billion") == [(3e9, "USD", False)]
    assert _values("300 rupees") == [(300.0, "INR", False)]
    assert _values("3 billion dollars") == [(3e9, "USD", False)]
    assert not numbers_consistent("$5 billion", ["₹5 billion"])
    assert numbers_consistent("₹5 billion", ["5 billion"])  # a bare number matches any unit
    assert numbers_consistent("5 billion", ["Rs 5 billion"])


def test_relative_tolerance() -> None:
    assert numbers_consistent("1.14 million units", ["1.15 million units"])
    assert not numbers_consistent("1.14 million units", ["1.3 million units"])
    assert not numbers_consistent("1.14 million", ["1.15 million"], rel_tol=0.001)


def test_every_claim_number_must_match() -> None:
    quotes = ["Sales rose to 1.14 million units in FY2025.", "Share reached 6.1%."]
    assert numbers_consistent("Sales hit 1.14 million in 2025, a 6.1% share", quotes)
    assert not numbers_consistent("Sales hit 1.14 million in 2025, a 7% share", quotes)
    assert numbers_consistent("Sales grew strongly", quotes)  # nothing to check
    assert not numbers_consistent("Sales were 1.14 million", [])


def test_not_numbers() -> None:
    assert parse_quantities("") == []
    assert parse_quantities("the 1st and 2nd waves, Q3, x86") == []
    assert _values("COVID 19 cases fell.") == [(19.0, None, False)]
    assert _values("It ended at 5.") == [(5.0, None, False)]
