"""Strict structured output: every LLM reply is JSON validated against a registered Pydantic model.

``strict_json_schema`` produces the schema sent as ``response_format`` (strict mode: every object
closed with ``additionalProperties: false`` and every property required). Validation-only keywords
(lengths, bounds, patterns, defaults) are stripped from what the model sees but still enforced by
Pydantic when the reply is parsed, because strict-mode providers reject several of them.
"""

import copy
import json
import re
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)
REGISTERED_SCHEMAS: dict[str, type[BaseModel]] = {}

_VALIDATION_ONLY = {
    "minItems",
    "maxItems",
    "minLength",
    "maxLength",
    "pattern",
    "format",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "default",
    "title",
    "uniqueItems",
}
_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)


class StructuredOutputError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


def register_schema(name: str) -> Callable[[type[T]], type[T]]:
    def decorator(model: type[T]) -> type[T]:
        if name in REGISTERED_SCHEMAS and REGISTERED_SCHEMAS[name] is not model:
            raise ValueError(f"schema name {name!r} already registered")
        REGISTERED_SCHEMAS[name] = model
        model.__schema_name__ = name  # type: ignore[attr-defined]
        return model

    return decorator


def schema_name(model: type[BaseModel]) -> str:
    return str(getattr(model, "__schema_name__", model.__name__))


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = copy.deepcopy(model.model_json_schema())
    _close(schema)
    return schema


def _close(schema: Any) -> None:
    """Close one schema node and recurse into sub-schemas (never into property-name maps)."""
    if not isinstance(schema, dict):
        return
    for key in _VALIDATION_ONLY & schema.keys():
        schema.pop(key)
    if "properties" in schema or schema.get("type") == "object":
        props = schema.setdefault("properties", {})
        schema["additionalProperties"] = False
        schema["required"] = list(props.keys())
        for sub in props.values():
            _close(sub)
    for key in ("items", "not"):
        _close(schema.get(key))
    for key in ("anyOf", "allOf", "oneOf", "prefixItems"):
        for sub in schema.get(key) or []:
            _close(sub)
    for sub in (schema.get("$defs") or {}).values():
        _close(sub)


def parse_structured[T: BaseModel](model: type[T], raw: str) -> T:
    fenced = _FENCE.match(raw)
    text = fenced.group(1) if fenced else raw
    try:
        return model.model_validate_json(text)
    except ValidationError as exc:
        raise StructuredOutputError(
            [f"{'.'.join(str(p) for p in e['loc']) or '<root>'}: {e['msg']}" for e in exc.errors()]
        ) from exc
    except json.JSONDecodeError as exc:  # pragma: no cover - pydantic wraps this as ValidationError
        raise StructuredOutputError([f"invalid JSON: {exc}"]) from exc
