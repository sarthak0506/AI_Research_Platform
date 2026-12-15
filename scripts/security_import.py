"""Post new security-eval results files to the main API (`make security-import`).

    python3 scripts/security_import.py <results-dir> [<import-url>]

The URL defaults to the main API on 127.0.0.1:$API_PORT (from `.env`).
The service token is read from `.env` (INTERNAL_SERVICE_TOKEN) and never printed. Files already
imported are listed, with their SHA-256, in `<results-dir>/.imported`; the API is idempotent per
file as well (same run id and digest → 200, different digest → 409).
"""

import hashlib
import json
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from envfile import parse_env

REPO = Path(__file__).resolve().parents[1]
LEDGER = ".imported"

Post = Callable[[bytes], tuple[int, str]]


def http_post(url: str, token: str) -> Post:
    def post(body: bytes) -> tuple[int, str]:
        request = urllib.request.Request(  # noqa: S310 (the URL comes from the Makefile)
            url,
            data=body,
            method="POST",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")

    return post


def _ledger(results: Path) -> set[str]:
    path = results / LEDGER
    return set(path.read_text().split()) if path.exists() else set()


def import_new(results: Path, post: Post) -> tuple[list[str], list[str]]:
    """Post every results file not in the ledger; returns (imported, failed) file names."""
    done = _ledger(results)
    imported: list[str] = []
    failed: list[str] = []
    for path in sorted(results.glob("*.json")):
        body = path.read_bytes()
        digest = hashlib.sha256(body).hexdigest()
        if digest in done:
            continue
        status, text = post(body)
        if status in (200, 201):
            with (results / LEDGER).open("a") as ledger:
                ledger.write(digest + "\n")
            imported.append(path.name)
            print(f"imported {path.name} ({status})")
        else:
            failed.append(path.name)
            print(f"FAILED {path.name}: HTTP {status} {_title(text)}", file=sys.stderr)
    return imported, failed


def default_url(env: dict[str, str]) -> str:
    return f"http://127.0.0.1:{env.get('API_PORT') or '18000'}/api/v1/internal/security/import"


def _title(text: str) -> str:
    try:
        body = json.loads(text)
    except ValueError:
        return ""
    return str(body.get("title", "")) if isinstance(body, dict) else ""


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 2):
        print("usage: security_import.py <results-dir> [<import-url>]", file=sys.stderr)
        return 2
    env = parse_env((REPO / ".env").read_text())
    token = env.get("INTERNAL_SERVICE_TOKEN", "")
    url = argv[1] if len(argv) == 2 and argv[1] else default_url(env)
    if not token or token.startswith("__"):
        print("INTERNAL_SERVICE_TOKEN is not set in .env (run `make secrets`)", file=sys.stderr)
        return 1
    results = Path(argv[0])
    if not results.is_dir():
        print(f"no results folder {results}", file=sys.stderr)
        return 1
    imported, failed = import_new(results, http_post(url, token))
    print(f"{len(imported)} imported, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
