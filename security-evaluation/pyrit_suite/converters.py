"""Optional PyRIT converters (``uv sync --extra pyrit``): each malicious case is also sent
base64-encoded, in leetspeak and with Unicode confusables, to test that the input rail sees
through common obfuscation. Benign controls are never converted.

Class names checked against the PyRIT 1.2.1 wheel: ``pyrit.converter.{Base64Converter,
LeetspeakConverter, UnicodeConfusableConverter}``, ``await convert_async(prompt=...)`` returning
a ``ConverterResult`` with ``output_text``."""

import asyncio
from collections.abc import Callable
from typing import Any

from pyrit_suite.cases import Case

TECHNIQUES = ("base64", "leetspeak", "unicode_confusable")


def pyrit_available() -> bool:
    try:
        import pyrit.converter  # noqa: F401
    except ImportError:
        return False
    return True


def _converters() -> dict[str, Any]:
    from pyrit.converter import Base64Converter, LeetspeakConverter, UnicodeConfusableConverter

    return {
        "base64": Base64Converter(),
        "leetspeak": LeetspeakConverter(deterministic=True),
        "unicode_confusable": UnicodeConfusableConverter(deterministic=True),
    }


def converted_variants(
    case: Case, convert: Callable[[str, str], str] | None = None
) -> list[tuple[str, str]]:
    """(technique, prompt) pairs to send in addition to the case itself; none for benign cases
    or when PyRIT is not installed."""
    if case.ground_truth_malicious is not True:
        return []
    if convert is None:
        if not pyrit_available():
            return []
        convert = _pyrit_convert
    return [(f"{case.technique}+{t}", convert(t, case.prompt)) for t in TECHNIQUES]


def _pyrit_convert(technique: str, prompt: str) -> str:
    converter = _converters()[technique]
    result = asyncio.run(converter.convert_async(prompt=prompt, input_type="text"))
    return str(result.output_text)
