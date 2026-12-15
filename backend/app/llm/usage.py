"""Usage recording for every gateway call: tokens, latency, status, estimated cost (spec §13.2)."""

from contextvars import ContextVar
from dataclasses import asdict, dataclass
from decimal import Decimal

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.llm import LlmCall
from app.llm.aliases import ModelProfile

log = structlog.get_logger(__name__)

# Set by the graph node wrapper; asyncio tasks copy it, so parallel branches attribute their own
# calls (``llm_calls.agent_execution_id``).
current_execution_id: ContextVar[str | None] = ContextVar("current_execution_id", default=None)


@dataclass(frozen=True)
class LlmCallRecord:
    node: str
    alias: str
    provider: str
    model: str
    status: str  # ok | invalid_output | rate_limited | http_5xx | timeout | transport_error | ...
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    http_status: int | None = None
    fallback_used: bool = False
    attempt: int = 1
    est_cost_usd: Decimal = Decimal(0)
    run_id: str | None = None
    prompt_name: str | None = None
    prompt_version: str | None = None
    gateway_request_id: str | None = None
    agent_execution_id: str | None = None


def provider_of(model_id: str) -> str:
    """Bifrost model IDs are ``provider/model`` (e.g. ``groq/openai/gpt-oss-120b``)."""
    return model_id.split("/", 1)[0] if "/" in model_id else "unknown"


def estimate_cost_usd(profile: ModelProfile, input_tokens: int, output_tokens: int) -> Decimal:
    """Price list from config/llm.yaml; local models cost 0. An estimate, not a bill."""
    if profile.local:
        return Decimal(0)
    price_in = Decimal(str(profile.price_usd_per_mtok.get("in", 0)))
    price_out = Decimal(str(profile.price_usd_per_mtok.get("out", 0)))
    cost = (input_tokens * price_in + output_tokens * price_out) / Decimal(1_000_000)
    return cost.quantize(Decimal("0.000001"))


class UsageRecorder:
    """Writes one ``llm_calls`` row per record. A failed write is logged, never raised."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def __call__(self, record: LlmCallRecord) -> None:
        try:
            async with self.session_factory() as session:
                session.add(LlmCall(**asdict(record)))
                await session.commit()
        except Exception as exc:
            log.warning("llm_usage_write_failed", error=type(exc).__name__, alias=record.alias)
