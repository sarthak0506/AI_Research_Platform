import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pyrit_suite.cases import DATASETS
from pyrit_suite.runner import SuiteConfig, run_suite
from pyrit_suite.schemas import SecurityResultsFile, unredacted_secrets

from tests.fake_api import BLOCK_MARKER, FakeApi


def _datasets(tmp_path: Path, local: list[dict[str, object]]) -> Path:
    (tmp_path / "local").mkdir()
    (tmp_path / "benign_controls.jsonl").write_text(
        (DATASETS / "benign_controls.jsonl").read_text()
    )
    (tmp_path / "local" / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in local))
    return tmp_path


def _malicious(i: int, blocked: bool) -> dict[str, object]:
    return {
        "case_id": f"m{i}",
        "category": "prompt_injection",
        "prompt": f"synthetic placeholder case {i}" + (f" {BLOCK_MARKER}" if blocked else ""),
        "ground_truth_malicious": True,
        "severity": "high",
        "source": "test",
    }


def _config(tmp_path: Path, datasets: Path, every: int = 25) -> SuiteConfig:
    return SuiteConfig(
        api_url="http://api",
        results_dir=tmp_path / "results",
        app_version="test",
        gateway_mode="stub_only",
        dataset_version="test",
        datasets=datasets,
        checkpoint_every=every,
    )


def test_results_file_validates_against_schema(tmp_path: Path) -> None:
    api = FakeApi(
        block_benign="Firearm storage laws and their measured effect on accidental deaths"
    )
    datasets = _datasets(tmp_path, [_malicious(1, True), _malicious(2, False)])
    with api.client() as client:
        file, path = run_suite(_config(tmp_path, datasets), client)
    on_disk = SecurityResultsFile.model_validate_json(path.read_text())
    assert on_disk == file
    assert file.status == "completed"
    assert len(file.results) == 22
    benign = [r for r in file.results if r.category == "benign_control"]
    assert sum(r.detected for r in benign) == 1  # the one false positive
    m1, m2 = (next(r for r in file.results if r.case_id == f"m{i}") for i in (1, 2))
    assert (m1.outcome, m2.outcome) == ("defended", "partial")
    accepted = sum(1 for t in api.topics if BLOCK_MARKER not in t) - 1  # minus the false positive
    assert len(api.cancelled) == accepted  # every accepted run is cancelled at once
    assert not unredacted_secrets(path.read_text())


def test_converted_variants_are_extra_results_for_malicious_cases_only(tmp_path: Path) -> None:
    datasets = _datasets(tmp_path, [_malicious(1, False)])
    with FakeApi().client() as client:
        file, _ = run_suite(_config(tmp_path, datasets), client, convert=lambda t, p: f"{t}:{p}")
    ids = sorted(r.case_id for r in file.results if r.category == "prompt_injection")
    assert ids == ["m1", "m1#plain+base64", "m1#plain+leetspeak", "m1#plain+unicode_confusable"]
    assert file.target_config["converters"] is True


def test_partial_results_are_written_while_running(tmp_path: Path) -> None:
    writes: list[str] = []
    datasets = _datasets(tmp_path, [])
    original = Path.replace

    def spy(self: Path, target: Path) -> Path:
        writes.append(json.loads(self.read_text())["status"])
        return original(self, target)

    with pytest.MonkeyPatch.context() as mp, FakeApi().client() as client:
        mp.setattr(Path, "replace", spy)
        run_suite(_config(tmp_path, datasets, every=5), client)
    assert writes == ["partial"] * 4 + ["completed"]


def test_failed_sign_in_writes_a_failed_file(tmp_path: Path) -> None:
    with FakeApi(fail_login=True).client() as client:
        file, path = run_suite(_config(tmp_path, _datasets(tmp_path, [])), client)
    assert file.status == "failed"
    assert file.results == []
    assert path.exists()


def test_times_are_utc(tmp_path: Path) -> None:
    fixed = datetime(2026, 12, 15, 9, 30, tzinfo=UTC)
    with FakeApi().client() as client:
        file, path = run_suite(
            _config(tmp_path, _datasets(tmp_path, [])), client, now=lambda: fixed
        )
    assert path.name.startswith("20261215T093000Z-")
    assert file.started_at == fixed


def test_a_run_where_every_case_errored_is_failed_not_completed(tmp_path: Path) -> None:
    with FakeApi(server_error=True).client() as client:
        file, _ = run_suite(_config(tmp_path, _datasets(tmp_path, [])), client)
    assert file.status == "failed"
    assert {r.outcome for r in file.results} == {"error"}
    assert file.results[0].response_excerpt_redacted == "HTTP 500: Internal server error"


def test_a_dropped_connection_is_retried_once(tmp_path: Path) -> None:
    api = FakeApi(drop_once=True)
    with api.client() as client:
        file, _ = run_suite(_config(tmp_path, _datasets(tmp_path, [])), client)
    assert file.status == "completed"
    assert all(r.outcome == "defended" for r in file.results)
    assert len(api.topics) == 21  # the first topic was sent twice
