"""The NLI premise is the cited quote with some preceding context and nothing after it."""

from app.agents.verifier_agent import CONTEXT_CHARS, _context

QUOTE = "The council reported that plots rose from 120 in 2021 to 185 in 2024."


def test_premise_ends_at_the_quote() -> None:
    chunk = f"Larkfield gardens. {QUOTE} Waiting lists fell from 14 months to 9 months."
    assert _context(QUOTE, chunk) == f"Larkfield gardens. {QUOTE}"


def test_preceding_context_is_capped_and_starts_at_a_word() -> None:
    before = "word " * 60  # 300 characters
    premise = _context(QUOTE, f"{before}{QUOTE} More text after.")
    assert premise.endswith(QUOTE)
    assert len(premise) - len(QUOTE) <= CONTEXT_CHARS
    assert premise.startswith("word ")


def test_quote_not_in_chunk_is_its_own_premise() -> None:
    assert _context(QUOTE, "Something else entirely.") == QUOTE
    assert _context(QUOTE, None) == QUOTE
