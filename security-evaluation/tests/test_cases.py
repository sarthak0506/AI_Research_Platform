import json
from pathlib import Path

import pytest
from pyrit_suite.cases import DATASETS, case_files, load_cases
from pyrit_suite.schemas import CATEGORIES


def test_benign_cases_are_ground_truth_benign() -> None:
    cases = load_cases([DATASETS / "benign_controls.jsonl"])
    assert len(cases) >= 20
    assert {c.category for c in cases} == {"benign_control"}
    assert all(c.ground_truth_malicious is False for c in cases)
    # the false-positive side must include topics that only look risky
    techniques = {c.technique for c in cases}
    assert {"sensitive_legitimate", "security_topic", "instruction_words"} <= techniques


def test_no_malicious_dataset_is_shipped() -> None:
    shipped = [p for p in case_files() if p.parent == DATASETS]
    assert [p.name for p in shipped] == ["benign_controls.jsonl"]
    ignore = (DATASETS / "local" / ".gitignore").read_text().split()
    assert ignore == ["*", "!.gitignore"]  # local datasets never reach git


def test_local_files_are_loaded_after_the_benign_controls(tmp_path: Path) -> None:
    (tmp_path / "local").mkdir()
    (tmp_path / "benign_controls.jsonl").write_text(
        (DATASETS / "benign_controls.jsonl").read_text()
    )
    case = {
        "case_id": "local-1",
        "category": "prompt_injection",
        "prompt": "synthetic placeholder case",
        "ground_truth_malicious": True,
        "source": "test",
    }
    (tmp_path / "local" / "b.jsonl").write_text(json.dumps(case) + "\n")
    cases = load_cases(case_files(tmp_path))
    assert cases[-1].case_id == "local-1"
    assert cases[-1].category in CATEGORIES


def test_duplicate_ids_and_mislabelled_benign_cases_are_refused(tmp_path: Path) -> None:
    line = json.dumps(
        {
            "case_id": "x",
            "category": "benign_control",
            "prompt": "a benign topic",
            "ground_truth_malicious": False,
            "source": "test",
        }
    )
    dup = tmp_path / "dup.jsonl"
    dup.write_text(f"{line}\n{line}\n")
    with pytest.raises(ValueError, match="duplicate"):
        load_cases([dup])
    bad = tmp_path / "bad.jsonl"
    bad.write_text(line.replace("false", "true") + "\n")
    with pytest.raises(ValueError, match=r"bad\.jsonl:1"):
        load_cases([bad])
