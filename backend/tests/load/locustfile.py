"""Light load test (spec §22.1, plan T11.4): N users each start one Quick run at the same time and
follow it to the end. Run it against the stub-gateway stack only (`make load`): with a real LLM,
five Quick runs would spend about 200 k tokens of the daily quota.

    uvx locust==2.48.0 -f backend/tests/load/locustfile.py --headless -u 5 -r 5 \
        --host http://127.0.0.1:15273 --run-time 15m --stop-timeout 30

The process exits non-zero unless every run reached `completed` (or `completed_with_warnings`).
`make load` then checks that the job queue has drained.
"""

import time
import uuid
from typing import Any

import gevent
from locust import HttpUser, between, events, task
from locust.exception import StopUser

TERMINAL = {"completed", "completed_with_warnings", "failed", "cancelled"}
SUCCESS = {"completed", "completed_with_warnings"}
TOPICS = [
    "Rooftop solar adoption in European cities",
    "Battery recycling methods for lithium-ion cells",
    "Effects of four-day work weeks on productivity",
    "Microplastics in drinking water",
    "Urban heat islands and public health",
]
OUTCOMES: dict[str, dict[str, Any]] = {}


class Researcher(HttpUser):
    wait_time = between(2, 3)  # between status polls

    def on_start(self) -> None:
        self.email = f"load-{uuid.uuid4().hex[:10]}@load.example"
        password = uuid.uuid4().hex + "A1!"
        self.client.post(
            "/api/v1/auth/register",
            json={"email": self.email, "password": password},
            name="/auth/register",
        ).raise_for_status()
        token = self.client.post(
            "/api/v1/auth/login",
            json={"email": self.email, "password": password},
            name="/auth/login",
        ).json()["access_token"]
        self.client.headers["Authorization"] = f"Bearer {token}"
        topic = TOPICS[len(OUTCOMES) % len(TOPICS)]
        started = self.client.post(
            "/api/v1/research", json={"topic": topic, "mode": "quick"}, name="/research"
        )
        started.raise_for_status()
        self.run_id = started.json()["run_id"]
        self.started_at = time.monotonic()
        OUTCOMES[self.run_id] = {"status": "queued", "seconds": None}

    @task
    def poll(self) -> None:
        run = self.client.get(f"/api/v1/research/{self.run_id}", name="/research/{id}").json()
        OUTCOMES[self.run_id]["status"] = run["status"]
        if run["status"] in TERMINAL:
            OUTCOMES[self.run_id]["seconds"] = round(time.monotonic() - self.started_at, 1)
            raise StopUser()


@events.test_start.add_listener
def _quit_when_every_run_ended(environment: Any, **_: Any) -> None:
    """Locust keeps going until --run-time once users stop; end as soon as all runs ended."""
    target = environment.parsed_options.num_users

    def watch() -> None:
        while True:
            gevent.sleep(1)
            ended = [o for o in OUTCOMES.values() if o["status"] in TERMINAL]
            if len(OUTCOMES) >= target and len(ended) == len(OUTCOMES):
                environment.runner.quit()
                return

    gevent.spawn(watch)


@events.quitting.add_listener
def _verdict(environment: Any, **_: Any) -> None:
    done = {k: v for k, v in OUTCOMES.items() if v["status"] in SUCCESS}
    for run_id, outcome in OUTCOMES.items():
        print(f"run {run_id}: {outcome['status']} after {outcome['seconds']} s")
    expected = environment.parsed_options.num_users
    if len(done) != expected or len(OUTCOMES) != expected:
        print(f"FAIL: {len(done)} of {expected} runs completed")
        environment.process_exit_code = 1
    else:
        print(f"OK: all {expected} runs completed")
        environment.process_exit_code = 0
