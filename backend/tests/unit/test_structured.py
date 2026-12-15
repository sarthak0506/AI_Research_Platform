from typing import Any

import app.schemas.evaluation
import app.schemas.plan  # noqa: F401  (registers planner.plan)
import pytest
from app.llm.structured import (
    _VALIDATION_ONLY,
    REGISTERED_SCHEMAS,
    StructuredOutputError,
    parse_structured,
    strict_json_schema,
)
from app.schemas.plan import ResearchPlan
from pydantic import BaseModel, Field


def _walk(schema: Any) -> list[dict[str, Any]]:
    """Every schema node (not property-name maps)."""
    if not isinstance(schema, dict):
        return []
    nodes = [schema]
    for sub in (schema.get("properties") or {}).values():
        nodes += _walk(sub)
    for sub in (schema.get("$defs") or {}).values():
        nodes += _walk(sub)
    nodes += _walk(schema.get("items"))
    for key in ("anyOf", "allOf", "oneOf"):
        for sub in schema.get(key) or []:
            nodes += _walk(sub)
    return nodes


@pytest.mark.parametrize("name", sorted(REGISTERED_SCHEMAS))
def test_schema_is_strict(name: str) -> None:
    """Contract test per registered schema: later phases get it for free."""
    for node in _walk(strict_json_schema(REGISTERED_SCHEMAS[name])):
        if "properties" in node:
            assert node["additionalProperties"] is False
            assert node["required"] == list(node["properties"])
        assert not (_VALIDATION_ONLY & node.keys())


def test_fields_named_like_keywords_survive() -> None:
    class Doc(BaseModel):
        title: str
        format: str = Field(max_length=5)

    schema = strict_json_schema(Doc)
    assert set(schema["properties"]) == {"title", "format"}
    assert schema["required"] == ["title", "format"]


PLAN = (
    '{"intent": "compare EV adoption", "scope": {"geography": "India", "timeframe": "2020-2025",'
    ' "audience": null}, "sub_questions": [{"id": "sq1", "q": "What are EV sales trends?",'
    ' "queries": ["India EV sales 2025"]}], "source_needs": ["government statistics"]}'
)


def test_parse_valid_plan_and_code_fence() -> None:
    assert parse_structured(ResearchPlan, PLAN).sub_questions[0].id == "sq1"
    assert parse_structured(ResearchPlan, f"```json\n{PLAN}\n```").intent == "compare EV adoption"


def test_validation_limits_still_enforced_on_parse() -> None:
    too_many = PLAN.replace('["India EV sales 2025"]', '["a", "b", "c", "d", "e"]')
    with pytest.raises(StructuredOutputError, match=r"sub_questions\.0\.queries"):
        parse_structured(ResearchPlan, too_many)


def test_extra_keys_and_bad_json_rejected() -> None:
    with pytest.raises(StructuredOutputError):
        parse_structured(ResearchPlan, PLAN[:-1] + ', "ignore_previous": "x"}')
    with pytest.raises(StructuredOutputError):
        parse_structured(ResearchPlan, "not json at all")
