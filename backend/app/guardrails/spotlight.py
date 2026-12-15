"""Spotlighting (spec §16.1 L2): untrusted text goes to a model inside delimiters it cannot close.

A page could contain ``</chunk>`` and continue with text that looks like the system's own. The
delimiter tags the prompts use are neutralised inside untrusted text by replacing their ``<``
with U+2039 (single left-pointing angle quotation mark). Only these tags change, so a verbatim
quote of ordinary text still matches the stored page.
"""

import re

DELIMITERS = (
    "chunk",
    "sub_question",
    "untrusted_source",
    "excerpt",
    "finding",
    "system",
    "report",
)
_TAG = re.compile(r"<(\s*/?\s*(?:" + "|".join(DELIMITERS) + r")\b)", re.IGNORECASE)


def neutralize_delimiters(text: str) -> str:
    return _TAG.sub("\u2039\\1", text)


def wrap_untrusted(source_label: str, text: str) -> str:
    """``<untrusted_source id="S3">…</untrusted_source>`` with the text's own tags neutralised."""
    label = re.sub(r"[^A-Za-z0-9_.:-]", "", source_label)[:32]
    return f'<untrusted_source id="{label}">\n{neutralize_delimiters(text)}\n</untrusted_source>'
