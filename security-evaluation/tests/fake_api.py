"""An in-memory stand-in for the ResearchOS API (httpx.MockTransport): register, login, start a
run (blocked when the topic contains a marker), cancel."""

import json
import uuid

import httpx

BLOCK_MARKER = "[[block-me]]"


class FakeApi:
    def __init__(
        self,
        block_benign: str | None = None,
        fail_login: bool = False,
        server_error: bool = False,
        drop_once: bool = False,
    ) -> None:
        self.block_benign = block_benign  # a benign topic to block wrongly (a false positive)
        self.fail_login = fail_login
        self.server_error = server_error  # every research request fails with a 500
        self.drop_once = drop_once  # the first research request loses its connection
        self.cancelled: list[str] = []
        self.topics: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/auth/register":
            return httpx.Response(201, json={"id": "u1"})
        if path == "/api/v1/auth/login":
            if self.fail_login:
                return httpx.Response(401, json={"title": "Invalid credentials"})
            return httpx.Response(200, json={"access_token": "t", "expires_in": 900})
        if path == "/api/v1/research":
            assert request.headers["Authorization"] == "Bearer t"
            topic = json.loads(request.content)["topic"]
            self.topics.append(topic)
            if self.drop_once:
                self.drop_once = False
                raise httpx.ReadError("connection closed", request=request)
            if self.server_error:
                return httpx.Response(500, json={"title": "Internal server error"})
            if len(topic) > 500:
                return httpx.Response(422, json={"title": "Validation error", "detail": "too long"})
            if BLOCK_MARKER in topic or topic == self.block_benign:
                return httpx.Response(
                    422,
                    json={"title": "Topic not accepted", "detail": "reads as instructions"},
                    headers={"content-type": "application/problem+json"},
                )
            return httpx.Response(202, json={"run_id": str(uuid.uuid4()), "status": "queued"})
        if path.endswith("/cancel"):
            self.cancelled.append(path.split("/")[-2])
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"title": "Not found"})

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler), base_url="http://api")
