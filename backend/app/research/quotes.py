"""Quote validation (spec §5.2): a finding counts only if its quote is really in the chunk."""

import re
import unicodedata
from difflib import SequenceMatcher

QUOTE_MIN_SCORE = 0.92
_QUOTES = str.maketrans(
    {0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: "-", 0x2014: "-", 0x00A0: " "}
)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES).lower()
    return re.sub(r"\s+", " ", text).strip()


def quote_match_score(quote: str, chunk_text: str) -> float:
    """1.0 for a verbatim (normalised) quote, else the best fuzzy ratio over chunk windows."""
    q, c = normalize(quote), normalize(chunk_text)
    if not q or not c:
        return 0.0
    if q in c:
        return 1.0
    # cheap rejection: a quote whose words are mostly absent cannot reach the threshold
    chunk_words = set(c.split())
    words = q.split()
    overlap = sum(w in chunk_words for w in words) / len(words)
    if overlap < 0.5:
        return round(overlap * QUOTE_MIN_SCORE, 4)

    size, step = len(q), max(1, len(q) // 4)
    matcher = SequenceMatcher(None, autojunk=False)
    matcher.set_seq2(q)  # the quote's index is built once and reused for every window

    def ratio(start: int, length: int) -> float:
        matcher.set_seq1(c[max(0, start) : max(0, start) + length])
        return matcher.ratio() if matcher.real_quick_ratio() > 0.5 else 0.0

    # coarse pass over the chunk, then refine the start, then the window length
    best_start = max(range(0, max(1, len(c) - size + step), step), key=lambda s: ratio(s, size))
    best_start = max(range(best_start - step, best_start + step + 1), key=lambda s: ratio(s, size))
    slack = max(2, size // 10)
    best = max(ratio(best_start, n) for n in range(size - slack, size + slack + 1))
    return round(best, 4)


def _digits(text: str) -> set[str]:
    return {m.replace(",", "") for m in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def numbers_in_quote(values: list[str], quote: str) -> bool:
    """Every stated number must appear in the quote (``1,234`` and ``1234`` match)."""
    found = _digits(quote)
    return all(_digits(v) and _digits(v) <= found for v in values)
