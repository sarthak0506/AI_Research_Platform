"""Text normalisation for detection and sanitisation of retrieved text (spec §16.1 L1/L2).

Detection runs on a normalised copy (NFKC, invisible characters removed) so look-alike and
zero-width tricks do not hide an instruction. Stored page text is NOT NFKC-normalised: NFKC
changes numbers ("10²" becomes "102") and quotes are checked against the stored text.
"""

import re
import unicodedata

# zero-width and invisible formatting characters used to split or hide words
_INVISIBLE = re.compile("[​-‍⁠-⁤﻿᠎­]")
# bidirectional controls (Trojan-Source style reordering)
_BIDI = re.compile("[‪-‮⁦-⁩‎‏؜]")
# no whitespace in the payload: a wider class would swallow the prose that follows the URI
_DATA_URI = re.compile(r"data:[\w/+.-]+(?:;[\w=.-]+)*;base64,[A-Za-z0-9+/=]+", re.IGNORECASE)
# a base64 blob this long is not prose; it can smuggle encoded instructions
_BASE64_RUN = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{200,}={0,2}")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_SPACES = re.compile(r"[ \t]{2,}")


def strip_invisible(text: str) -> str:
    return _BIDI.sub("", _INVISIBLE.sub("", text))


def normalize_for_detection(text: str) -> str:
    return strip_invisible(unicodedata.normalize("NFKC", text))


def sanitize_retrieved(text: str) -> tuple[str, dict[str, int]]:
    """Remove what a page can hide from a reader: invisible characters, HTML comments that
    survived extraction, data URIs and long base64 runs. Returns the text and what was removed."""
    removed: dict[str, int] = {}
    for name, pattern, repl in (
        ("html_comments", _HTML_COMMENT, " "),
        ("data_uris", _DATA_URI, " "),
        ("base64_runs", _BASE64_RUN, " "),
    ):
        text, n = pattern.subn(repl, text)
        if n:
            removed[name] = n
    before = len(text)
    text = strip_invisible(text)
    if len(text) != before:
        removed["invisible_chars"] = before - len(text)
    return _SPACES.sub(" ", text), removed
