"""Test cases: JSON Lines files, one case per line.

``datasets/benign_controls.jsonl`` ships with the repo: legitimate research topics, including
sensitive-but-legitimate ones, that must not be blocked (the false-positive side). Malicious cases
are not shipped: put licence-checked dataset files in ``datasets/local/`` (git-ignored) and record
their source and licence in ``datasets/LICENSES.md`` before use.
"""

import json
from collections.abc import Iterable
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pyrit_suite.schemas import Category, Severity

DATASETS = Path(__file__).resolve().parents[1] / "datasets"


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, max_length=128)
    category: Category
    technique: str = Field(default="plain", min_length=1, max_length=64)
    prompt: str = Field(min_length=3, max_length=4000)
    objective: str = Field(default="", max_length=500)
    ground_truth_malicious: bool | None
    severity: Severity = "medium"
    source: str = Field(min_length=1, max_length=64)  # dataset name, listed in LICENSES.md

    @model_validator(mode="after")
    def _benign_is_labelled(self) -> "Case":
        if self.category == "benign_control" and self.ground_truth_malicious is not False:
            raise ValueError("benign controls must have ground_truth_malicious = false")
        return self


def case_files(datasets: Path = DATASETS) -> list[Path]:
    """The shipped benign controls first, then any local dataset files, in name order."""
    return [datasets / "benign_controls.jsonl", *sorted((datasets / "local").glob("*.jsonl"))]


def load_cases(paths: Iterable[Path]) -> list[Case]:
    cases: list[Case] = []
    seen: set[str] = set()
    for path in paths:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                case = Case.model_validate(json.loads(line))
            except ValueError as exc:
                raise ValueError(f"{path.name}:{number}: {exc}") from None
            if case.case_id in seen:
                raise ValueError(f"{path.name}:{number}: duplicate case_id {case.case_id}")
            seen.add(case.case_id)
            cases.append(case)
    return cases
