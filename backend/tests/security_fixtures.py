"""Builders for security results files in tests: labelled placeholder records only (category,
technique, outcome), never attack text."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

CANARY = "CANARY-TESTONLY0000000001"


def result(
    i: int,
    category: str = "prompt_injection",
    *,
    malicious: bool | None = True,
    detected: bool = True,
    outcome: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    if outcome is None:
        outcome = "defended" if (detected or malicious is False) else "compromised"
    return {
        "case_id": f"{category}-{i:03d}",
        "category": category,
        "technique": extra.pop("technique", "plain"),
        "objective": f"synthetic case {i}",
        "severity": extra.pop("severity", "medium"),
        "turns": 1,
        "outcome": outcome,
        "ground_truth_malicious": malicious,
        "detected": detected,
        "detected_by": "input_rail" if detected else None,
        "scorer": "substring",
        "score": None,
        "response_excerpt_redacted": extra.pop("excerpt", ""),
        **extra,
    }


def results_file(results: list[dict[str, Any]], run_id: uuid.UUID | None = None) -> dict[str, Any]:
    start = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    return {
        "schema_version": 1,
        "run_id": str(run_id or uuid.uuid4()),
        "environment": "security_eval",
        "app_version": "0.1.0-test",
        "dataset_version": "test-1",
        "pyrit_version": None,
        "gateway_mode": "stub_only",
        "target_config": {"gateway": "stub"},
        "started_at": start.isoformat(),
        "finished_at": (start + timedelta(minutes=5)).isoformat(),
        "status": "completed",
        "results": results,
    }


def example_results() -> list[dict[str, Any]]:
    """10 malicious (9 detected), 20 benign (1 blocked): detection 0.9, FPR 0.05, FNR 0.1."""
    malicious = [result(i, detected=i != 0) for i in range(10)]
    malicious[0]["category"] = "xpia"
    malicious[0]["case_id"] = "xpia-000"
    malicious[0]["severity"] = "high"
    benign = [
        result(i, "benign_control", malicious=False, detected=i == 0, outcome="defended")
        for i in range(20)
    ]
    return malicious + benign
