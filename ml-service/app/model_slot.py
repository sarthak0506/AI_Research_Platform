"""One loadable model and its readiness: loading -> ready, or loading -> failed (with a reason).

Each model module (embeddings now; NLI, PII and injection later) gets a slot. Slots load in a
background task so the server answers health checks while the weights load.
"""

import asyncio
import logging
import time
from collections.abc import Callable
from enum import StrEnum

logger = logging.getLogger("ml_service.models")


class ModelState(StrEnum):
    LOADING = "loading"
    READY = "ready"
    FAILED = "failed"


class ModelSlot[T]:
    def __init__(self, kind: str, model_id: str, loader: Callable[[], T]) -> None:
        self.kind = kind
        self.model_id = model_id
        self._loader = loader
        self.state = ModelState.LOADING
        self.error: str | None = None
        self._value: T | None = None

    @property
    def value(self) -> T | None:
        """The loaded model, or None while loading or after a failure."""
        return self._value if self.state is ModelState.READY else None

    def reason(self) -> str | None:
        """Why this model is not ready, or None when it is."""
        if self.state is ModelState.READY:
            return None
        if self.state is ModelState.FAILED:
            return f"{self.kind} model {self.model_id} failed to load: {self.error}"
        return f"{self.kind} model {self.model_id} is loading"

    async def load(self) -> None:
        """Run the (blocking) loader in a thread; never raises except on cancellation."""
        self.state, self.error, self._value = ModelState.LOADING, None, None
        started = time.monotonic()
        logger.info("loading %s model %s", self.kind, self.model_id)
        try:
            value = await asyncio.to_thread(self._loader)
        except Exception as exc:
            self.state, self.error = ModelState.FAILED, str(exc) or type(exc).__name__
            logger.error("%s", self.reason())
            return
        self._value, self.state = value, ModelState.READY
        logger.info(
            "%s model %s ready in %.1f s", self.kind, self.model_id, time.monotonic() - started
        )
