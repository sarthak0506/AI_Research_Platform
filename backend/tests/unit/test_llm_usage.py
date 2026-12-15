from decimal import Decimal

from app.llm.aliases import ModelProfile
from app.llm.usage import estimate_cost_usd, provider_of


def test_cost_uses_configured_price_per_million_tokens() -> None:
    large = ModelProfile(name="large", id="groq/x", price_usd_per_mtok={"in": 0.33, "out": 0.71})
    # 1,000,000 * 0.33 / 1e6 + 500,000 * 0.71 / 1e6 = 0.33 + 0.355
    assert estimate_cost_usd(large, 1_000_000, 500_000) == Decimal("0.685000")
    assert estimate_cost_usd(large, 1200, 300) == Decimal("0.000609")


def test_local_models_cost_nothing() -> None:
    local = ModelProfile(
        name="fallback", id="ollama/qwen3:4b", local=True, price_usd_per_mtok={"in": 9, "out": 9}
    )
    assert estimate_cost_usd(local, 10_000, 10_000) == Decimal(0)


def test_provider_from_gateway_model_id() -> None:
    assert provider_of("groq/openai/gpt-oss-120b") == "groq"
    assert provider_of("gemini/gemma-4-31b-it") == "gemini"
    assert provider_of("bare-model") == "unknown"
