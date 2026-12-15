"""The real Presidio pipeline (installed in the image, no download) on synthetic identifiers.

Every identifier here is made up; the Aadhaar number gets a valid Verhoeff check digit because
Presidio's recogniser validates it.
"""

import pytest
from app.pii import PresidioPii, mask, merge_spans
from app.settings import DEFAULT_PII_SPACY_MODEL, DEFAULT_PII_THRESHOLD

_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]
_INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def with_verhoeff(digits: str) -> str:
    check = 0
    for i, ch in enumerate(reversed(digits)):
        check = _D[check][_P[(i + 1) % 8][int(ch)]]
    return digits + str(_INV[check])


AADHAAR = with_verhoeff("23456789012")


@pytest.fixture(scope="module")
def pii() -> PresidioPii:
    return PresidioPii.load(DEFAULT_PII_SPACY_MODEL, DEFAULT_PII_THRESHOLD)


def _masked(pii: PresidioPii, text: str) -> str:
    return mask(text, merge_spans(pii.analyze(text)))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            f"My PAN is ABCPE1234F and Aadhaar {AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}.",
            "My PAN is <IN_PAN> and Aadhaar <IN_AADHAAR>.",
        ),
        ("Write to priya.s@example.org today.", "Write to <EMAIL_ADDRESS> today."),
        ("GSTIN 27AAPFU0939F1ZV was cancelled.", "GSTIN <IN_GSTIN> was cancelled."),
        ("Vehicle MH12AB1234 was towed.", "Vehicle <IN_VEHICLE_REGISTRATION> was towed."),
        ("Card 4111 1111 1111 1111 expired.", "Card <CREDIT_CARD> expired."),
        ("Call +91 98765 43210 after six.", "Call <PHONE_NUMBER> after six."),
        ("My phone number is 98765 43210.", "My phone number is <PHONE_NUMBER>."),
    ],
)
def test_identifiers_are_masked(pii: PresidioPii, text: str, expected: str) -> None:
    assert _masked(pii, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Nandan Nilekani said Infosys in Bengaluru hired 50,000 graduates in FY2024.",
        "Employment rose 12.5% between 2020 and 2024, adding 1,20,000 jobs (NASSCOM 2023, p. 14).",
        "Revenue was 98765 43210 rupees in 2023.",
        "See https://www.meity.gov.in/ and DOI 10.1145/3442188.3445922 for details.",
        "Kenya installed 120 MW of rooftop solar; Kisumu and Nairobi led adoption.",
    ],
)
def test_research_text_is_left_alone(pii: PresidioPii, text: str) -> None:
    assert _masked(pii, text) == text


def test_only_masked_entities_are_requested(pii: PresidioPii) -> None:
    assert "PERSON" not in pii.entities()
    assert "LOCATION" not in pii.entities()
    assert {"IN_AADHAAR", "IN_PAN", "IN_GSTIN"} <= set(pii.entities())


def test_named_entities_tell_india_from_the_us(pii: PresidioPii) -> None:
    india = pii.named_entities("Impact of generative AI on employment in India in 2024")
    us = pii.named_entities("Impact of generative AI on employment in the United States")
    assert ("place", "India") in india
    assert any(label == "date" and "2024" in text for label, text in india)
    assert any(label == "place" and "United States" in text for label, text in us)
