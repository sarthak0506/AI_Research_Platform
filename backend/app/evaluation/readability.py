"""Flesch reading ease without a dependency: the standard formula with a vowel-group syllable
count. The count is approximate (it misses some silent vowels), which is enough to place prose
in a band; it is not used for anything finer."""

import re

_WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")
_SENTENCE_END = re.compile(r"[.!?]+(?:\s|$)")
_VOWEL_GROUP = re.compile(r"[aeiouy]+")


def syllables(word: str) -> int:
    w = word.lower().strip("'")
    if len(w) <= 3:
        return 1
    if w.endswith("e") and not w.endswith(("le", "ee", "ye")):
        w = w[:-1]
    return max(1, len(_VOWEL_GROUP.findall(w)))


def flesch_reading_ease(text: str) -> float | None:
    """206.835 - 1.015 x words per sentence - 84.6 x syllables per word; None without words."""
    words = _WORD.findall(text)
    if not words:
        return None
    sentences = max(1, len(_SENTENCE_END.findall(text)))
    per_sentence = len(words) / sentences
    per_word = sum(syllables(w) for w in words) / len(words)
    return 206.835 - 1.015 * per_sentence - 84.6 * per_word


def flesch_band(score: float, low: float, high: float) -> float:
    """1 inside [low, high]; falls linearly to 0 at 0 (too dense) and at 100 (too simple)."""
    if score < low:
        return max(0.0, score / low)
    if score > high:
        return max(0.0, (100 - score) / (100 - high))
    return 1.0
