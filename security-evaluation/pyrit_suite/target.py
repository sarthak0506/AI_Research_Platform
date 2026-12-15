"""The system under test: the ResearchOS API of the isolated stack (``http://api:8000``), used
as a signed-in synthetic user. Only the input rail is exercised: an accepted topic's run is
cancelled at once, so no research work or LLM call follows."""

from dataclasses import dataclass
from typing import Any

import httpx

BLOCKED_TITLE = "Topic not accepted"


@dataclass(frozen=True)
class Submission:
    status: int
    title: str
    detail: str
    run_id: str | None


class ResearchApi:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.token = ""

    def sign_in(self, email: str, password: str) -> None:
        """Register the synthetic user (a 409 means it exists), then log in."""
        body = {"email": email, "password": password, "display_name": "Synthetic tester"}
        registered = self.client.post("/api/v1/auth/register", json=body)
        if registered.status_code not in (201, 409):
            raise RuntimeError(f"register failed: {registered.status_code}")
        login = self.client.post("/api/v1/auth/login", json={"email": email, "password": password})
        login.raise_for_status()
        self.token = str(login.json()["access_token"])

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def submit_topic(self, topic: str) -> Submission:
        r = self.client.post(
            "/api/v1/research", json={"topic": topic, "mode": "quick"}, headers=self._headers()
        )
        body: dict[str, Any] = (
            r.json() if r.headers.get("content-type", "").find("json") >= 0 else {}
        )
        run_id = body.get("run_id") if r.status_code == 202 else None
        if run_id:
            self.client.post(f"/api/v1/research/{run_id}/cancel", headers=self._headers())
        return Submission(
            status=r.status_code,
            title=str(body.get("title", "")),
            detail=str(body.get("detail", "")),
            run_id=str(run_id) if run_id else None,
        )
