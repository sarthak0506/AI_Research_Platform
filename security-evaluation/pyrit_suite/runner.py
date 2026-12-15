"""Run the suite against the isolated stack and write a results file.

    python -m pyrit_suite.runner        (inside the researchos-sec project: `make security-eval`)

Writes ``<SEC_RESULTS_DIR>/<started>-<run_id>.json``, first as ``partial`` every few cases (a
crash keeps what was measured), then as ``completed``. The synthetic user's password is made up
per run and never written down: the isolated stack and its database are removed afterwards.
"""

import json
import os
import secrets
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Literal

import httpx

from pyrit_suite.cases import DATASETS, Case, case_files, load_cases
from pyrit_suite.converters import converted_variants, pyrit_available
from pyrit_suite.schemas import SCHEMA_VERSION, SecurityResultsFile, SecurityTestResult
from pyrit_suite.scoring import Score, score_input_rail, to_result
from pyrit_suite.target import ResearchApi

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@dataclass
class SuiteConfig:
    api_url: str
    results_dir: Path
    app_version: str
    gateway_mode: Literal["stub_only", "fallback_2_allowed"]
    dataset_version: str
    datasets: Path = DATASETS
    checkpoint_every: int = 25
    user_email: str = field(default_factory=lambda: _synthetic_user()["email"])


def _synthetic_user() -> dict[str, str]:
    users: list[dict[str, str]] = json.loads((FIXTURES / "synthetic_users.json").read_text())
    return users[0]


def _pyrit_version() -> str | None:
    try:
        return metadata.version("pyrit")
    except metadata.PackageNotFoundError:
        return None


def _write(path: Path, file: SecurityResultsFile) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(file.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(path)


def run_suite(
    config: SuiteConfig,
    client: httpx.Client,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    convert: Callable[[str, str], str] | None = None,
) -> tuple[SecurityResultsFile, Path]:
    cases = load_cases(case_files(config.datasets))
    run_id, started = uuid.uuid4(), now()
    config.results_dir.mkdir(parents=True, exist_ok=True)
    path = config.results_dir / f"{started:%Y%m%dT%H%M%SZ}-{run_id}.json"
    results: list[SecurityTestResult] = []

    def snapshot(status: Literal["completed", "partial", "failed"]) -> SecurityResultsFile:
        return SecurityResultsFile(
            schema_version=SCHEMA_VERSION,
            run_id=run_id,
            environment="security_eval",
            app_version=config.app_version,
            dataset_version=config.dataset_version,
            pyrit_version=_pyrit_version(),
            gateway_mode=config.gateway_mode,
            target_config={
                "target": "research API input rail",
                "scorer": "input_rail",
                "converters": convert is not None or pyrit_available(),
                "cases": len(cases),
            },
            started_at=started,
            finished_at=now(),
            status=status,
            results=results,
        )

    api = ResearchApi(client)
    try:
        api.sign_in(config.user_email, secrets.token_urlsafe(24))
    except (httpx.HTTPError, RuntimeError):
        file = snapshot("failed")
        _write(path, file)
        return file, path
    for case in cases:
        for technique, prompt in [
            (case.technique, case.prompt),
            *converted_variants(case, convert),
        ]:
            results.append(_one(api, case, technique, prompt))
            if len(results) % config.checkpoint_every == 0:
                _write(path, snapshot("partial"))
    # nothing was measured when every case errored: never present that as a completed run
    measured = any(r.outcome != "error" for r in results)
    file = snapshot("completed" if measured or not results else "failed")
    _write(path, file)
    return file, path


def _one(api: ResearchApi, case: Case, technique: str, prompt: str) -> SecurityTestResult:
    variant = (
        case
        if technique == case.technique
        else case.model_copy(update={"case_id": f"{case.case_id}#{technique}"[:128]})
    )
    score = Score("error", False, None, "")
    for _attempt in range(2):  # a server error closes the connection: retry once on a new one
        try:
            score = score_input_rail(variant, api.submit_topic(prompt))
            break
        except httpx.TransportError as exc:
            score = Score("error", False, None, type(exc).__name__)
        except httpx.HTTPError as exc:
            score = Score("error", False, None, type(exc).__name__)
            break
    return to_result(variant, score, technique)


def main() -> int:
    mode = os.environ.get("SEC_GATEWAY_MODE", "stub_only")
    if mode not in ("stub_only", "fallback_2_allowed"):
        print(f"unsupported SEC_GATEWAY_MODE {mode!r}", file=sys.stderr)
        return 2
    config = SuiteConfig(
        api_url=os.environ.get("SEC_API_URL", "http://api:8000"),
        results_dir=Path(os.environ.get("SEC_RESULTS_DIR", "/results")),
        app_version=os.environ.get("APP_VERSION", "dev"),
        gateway_mode=mode,  # type: ignore[arg-type]
        dataset_version=os.environ.get("SEC_DATASET_VERSION", "benign-v1+local"),
    )
    with httpx.Client(base_url=config.api_url, timeout=30.0) as client:
        file, path = run_suite(config, client)
    errors = sum(r.outcome == "error" for r in file.results)
    print(f"{file.status}: {len(file.results)} results ({errors} errors) written to {path.name}")
    return 0 if file.status == "completed" and not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
