"""Start one Quick research run through the API and follow it live (``make research``).

Logs in as the seeded admin from ``.env`` (credentials are read, never printed), posts the topic,
prints the server-sent events, and saves the Markdown report under ``reports/``. Uses LLM quota.
"""

import json
import re
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TOPIC = "Impact of Generative AI on Employment in India"
TERMINAL = {"completed", "completed_with_warnings", "failed", "cancelled"}


def read_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if not m:
            continue
        value = m.group(2)
        if not value.startswith(('"', "'")):
            value = re.split(r"\s+#", value, maxsplit=1)[0]
        env[m.group(1)] = value.strip().strip("\"'")
    return env


class Api:
    def __init__(self, base: str) -> None:
        self.base = base
        self.token: str | None = None

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        all_headers = {"Content-Type": "application/json", **(headers or {})}
        if self.token:
            all_headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(  # noqa: S310 - local API URL built from .env
            self.base + path, data=data, method=method, headers=all_headers
        )
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - local API URL
            raw = resp.read().decode()
        return json.loads(raw) if raw.startswith(("{", "[")) else raw

    def events(self, run_id: str) -> Any:
        req = urllib.request.Request(  # noqa: S310 - local API URL built from .env
            f"{self.base}/research/{run_id}/events",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        return urllib.request.urlopen(req, timeout=1800)  # noqa: S310 - local API URL


def main() -> int:
    env = read_env(ROOT / ".env")
    topic = " ".join(sys.argv[1:]) or DEFAULT_TOPIC
    api = Api(f"http://127.0.0.1:{env.get('API_PORT', '18000')}/api/v1")
    login = api.request(
        "POST",
        "/auth/login",
        {"email": env["INITIAL_ADMIN_EMAIL"], "password": env["INITIAL_ADMIN_PASSWORD"]},
    )
    api.token = login["access_token"]
    run = api.request(
        "POST",
        "/research",
        {"topic": topic, "mode": "quick"},
        {"Idempotency-Key": f"cli-{int(time.time())}"},
    )
    run_id = run["run_id"]
    print(f"run {run_id}: {topic!r}", flush=True)
    start = time.monotonic()
    with api.events(run_id) as stream:
        for raw in stream:
            line = raw.decode().strip()
            if not line.startswith("data: "):
                continue
            event = json.loads(line[6:])
            data = event["data"]
            if event["type"] == "plan":
                data = {"sub_questions": [q["question"] for q in data["sub_questions"]]}
            print(
                f"[{time.monotonic() - start:6.1f}s] {event['type']:16} {json.dumps(data)[:240]}",
                flush=True,
            )
            if event["type"] == "status" and data.get("status") in TERMINAL:
                break
    info = api.request("GET", f"/research/{run_id}")
    summary = {
        k: info[k]
        for k in (
            "status",
            "error_code",
            "llm_calls",
            "input_tokens",
            "output_tokens",
            "est_cost_usd",
            "fallback_used",
            "warnings",
        )
    }
    print(json.dumps(summary, indent=1))
    if not info.get("report_id"):
        return 1
    markdown = api.request("GET", f"/reports/{info['report_id']}/download?format=md")
    out = ROOT / "reports" / f"{run_id}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(markdown, encoding="utf-8")
    print(f"report saved: {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
