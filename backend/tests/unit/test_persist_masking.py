"""Output rails mask the stored structured report, tables included, not only the Markdown."""

import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest
from app.guardrails.providers import LocalGuardrailProvider
from app.tools.ml_client import MlServiceClient
from app.workflows.nodes.persist import _mask_output, _text_slots
from tests.guard_fakes import FakeMl

PAN = "ABCDE1234F"  # synthetic test PAN  # pragma: allowlist secret


def _draft() -> dict[str, Any]:
    return {
        "title": f"Report on {PAN}",
        "sections": [
            {
                "key": "key_findings",
                "blocks": [
                    {"type": "paragraph", "claims": [{"text": f"Claim with {PAN}."}]},
                    {
                        "type": "table",
                        "caption": f"Caption {PAN}",
                        "columns": ["Name", f"Id {PAN}"],
                        "rows": [["a", PAN], ["b", "clean"]],
                        "finding_ids": [],
                    },
                ],
            }
        ],
    }


def test_text_slots_cover_tables() -> None:
    draft = _draft()
    texts = [str(c[k]) for c, k in _text_slots(draft)]
    assert texts == [
        f"Report on {PAN}",
        f"Claim with {PAN}.",
        f"Caption {PAN}",
        "Name",
        f"Id {PAN}",
        "a",
        PAN,
        "b",
        "clean",
    ]


@pytest.mark.asyncio
async def test_mask_output_masks_table_cells_in_the_structured_report() -> None:
    draft = _draft()
    added: list[Any] = []
    session = SimpleNamespace(add_all=added.extend)
    deps = SimpleNamespace(guardrails=LocalGuardrailProvider(cast(MlServiceClient, FakeMl())))
    state = {"run_id": str(uuid.uuid4()), "user_id": str(uuid.uuid4())}
    warnings: list[dict[str, Any]] = []
    markdown = await _mask_output(
        cast(Any, deps), cast(Any, state), draft, f"# {PAN}\n", cast(Any, session), warnings
    )
    assert PAN not in markdown
    visible = [str(c[k]) for c, k in _text_slots(draft)]
    assert not any(PAN in text for text in visible), visible
    assert visible[-1] == "clean"
    assert [w["code"] for w in warnings] == ["output_masked"]
    assert added  # the masking is recorded as guardrail events
