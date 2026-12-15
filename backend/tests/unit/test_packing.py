import itertools
from pathlib import Path

import pytest
from app.llm.aliases import LlmConfig, ModelProfile, load_llm_config, resolve_alias
from app.llm.packing import ChunkRef, PackBudget, pack_batches, pack_budget, packed_tokens
from envfile import parse_env
from hypothesis import given
from hypothesis import strategies as st


@pytest.fixture(scope="module")
def config(repo_root: Path) -> LlmConfig:
    env = parse_env((repo_root / ".env.example").read_text())
    return load_llm_config(repo_root / "config/llm.yaml", env)


@pytest.fixture(scope="module")
def small(config: LlmConfig) -> ModelProfile:
    return config.models["small"]


@pytest.fixture(scope="module")
def extractor_max_tokens(config: LlmConfig) -> int:
    return int(resolve_alias(config, "extractor").params["max_tokens"])


def _chunks(sizes: list[int]) -> list[ChunkRef]:
    """Chunks of the given character lengths, scored so the first is the best."""
    return [
        ChunkRef(f"c{i}", ("lorem ipsum " * (size // 12 + 1))[:size], 1.0 - i / (len(sizes) + 1))
        for i, size in enumerate(sizes)
    ]


def _batch_tokens(batch: list[ChunkRef]) -> int:
    return sum(packed_tokens(c.text) for c in batch)


def test_pack_budget_formula(small: ModelProfile, extractor_max_tokens: int) -> None:
    assert (small.quota["tpm"], small.max_context_tokens, extractor_max_tokens) == (
        8000,
        None,
        2000,
    )
    assert pack_budget(small, extractor_max_tokens) == PackBudget(8000 - 2000 - 500)
    assert pack_budget(small, 2000, safety_margin=0).input_tokens == 6000
    # the smaller of model context and TPM wins
    local = ModelProfile(name="local", id="m", max_context_tokens=7500, quota={"tpm": 8000})
    assert pack_budget(local, 2000).input_tokens == 5000
    roomy = ModelProfile(name="roomy", id="m", max_context_tokens=128_000, quota={"tpm": 30_000})
    assert pack_budget(roomy, 2000).input_tokens == 27_500


def test_pack_budget_rejects_no_room(small: ModelProfile) -> None:
    with pytest.raises(ValueError, match="no room"):
        pack_budget(small, max_output=7600)
    with pytest.raises(ValueError, match="no context or TPM limit"):
        pack_budget(ModelProfile(name="x", id="m"), 2000)


def test_no_batch_exceeds_budget(small: ModelProfile, extractor_max_tokens: int) -> None:
    budget = pack_budget(small, extractor_max_tokens)
    assert budget.input_tokens == 5500
    chunks = _chunks([1600, 400, 3000, 1600, 2200, 900, 1600, 5000, 120, 1600] * 4)
    batches = pack_batches(chunks, budget)
    assert len(batches) > 1
    assert all(_batch_tokens(b) <= budget.input_tokens for b in batches)
    assert [c.chunk_id for b in batches for c in b] == [c.chunk_id for c in chunks]
    # greedy: a batch is closed only when the next chunk would not fit
    for batch, following in itertools.pairwise(batches):
        assert _batch_tokens(batch) + packed_tokens(following[0].text) > budget.input_tokens


def test_tokens_counted_with_ten_percent_margin() -> None:
    assert packed_tokens("") == 0
    assert packed_tokens("x" * 400) == 110  # estimate_tokens 100, +10 %
    assert packed_tokens("x" * 40) == 11  # exact integer arithmetic, no 11.000000000000002
    assert packed_tokens("x" * 4) == 2  # 1.1 rounds up


def test_top_k_by_score_in_score_order() -> None:
    chunks = [ChunkRef("low", "a", 0.1), ChunkRef("high", "b", 0.9), ChunkRef("mid", "c", 0.5)]
    batches = pack_batches(chunks, PackBudget(1000), top_k=2)
    assert [[c.chunk_id for c in b] for b in batches] == [["high", "mid"]]
    assert pack_batches(chunks, PackBudget(1000), top_k=0) == []
    assert pack_batches([], PackBudget(1000)) == []
    tied = [ChunkRef("b", "x", 0.5), ChunkRef("a", "y", 0.5)]
    assert [c.chunk_id for c in pack_batches(tied, PackBudget(1000))[0]] == ["a", "b"]


def test_fallback_batches_are_half_size(small: ModelProfile, extractor_max_tokens: int) -> None:
    profile = small.model_copy(update={"batch_shrink": 0.5})
    normal = pack_budget(profile, extractor_max_tokens)
    fallback = pack_budget(profile, extractor_max_tokens, fallback=True)
    assert fallback.input_tokens == normal.input_tokens // 2 == 2750

    chunks = _chunks([1000] * 60)  # 275 packed tokens each
    normal_batches = pack_batches(chunks, normal)
    fallback_batches = pack_batches(chunks, fallback)
    assert max(len(b) for b in fallback_batches) == max(len(b) for b in normal_batches) // 2
    assert all(_batch_tokens(b) <= fallback.input_tokens for b in fallback_batches)
    # without a batch_shrink on the profile the fallback flag changes nothing
    assert pack_budget(small, extractor_max_tokens, fallback=True) == normal


def test_oversized_single_chunk_is_split_not_dropped() -> None:
    budget = PackBudget(5500)
    text = " ".join(f"word{i}" for i in range(6000))  # ~ 37 k chars, ~ 10 k packed tokens
    chunks = [ChunkRef("small", "short text", 0.9), ChunkRef("big", text, 0.5)]
    batches = pack_batches(chunks, budget)
    pieces = [c for b in batches for c in b]
    assert pieces[0].chunk_id == "small"
    parts = [c for c in pieces if c.chunk_id.startswith("big")]
    assert len(parts) >= 2
    assert [c.chunk_id for c in parts] == [f"big#p{n}" for n in range(1, len(parts) + 1)]
    assert "".join(c.text for c in parts) == text  # nothing lost, nothing duplicated
    assert all(c.score == 0.5 for c in parts)
    assert all(_batch_tokens(b) <= budget.input_tokens for b in batches)
    # cut at whitespace when there is any: no part ends inside a word
    assert all(p.text.endswith(" ") for p in parts[:-1])

    unbroken = ChunkRef("blob", "x" * 50_000, 1.0)
    blob_parts = [c for b in pack_batches([unbroken], budget) for c in b]
    assert "".join(c.text for c in blob_parts) == unbroken.text
    assert all(packed_tokens(c.text) <= budget.input_tokens for c in blob_parts)


def test_budget_too_small_for_any_text() -> None:
    with pytest.raises(ValueError, match="budget"):
        pack_batches([ChunkRef("c", "abc", 1.0)], PackBudget(1))


@given(
    st.lists(
        st.tuples(
            st.text(alphabet="ab \n", max_size=600),
            st.floats(min_value=0, max_value=1, allow_nan=False),
        ),
        max_size=25,
    ),
    st.integers(min_value=2, max_value=120),
    st.one_of(st.none(), st.integers(min_value=0, max_value=30)),
)
def test_packing_preserves_all_chunk_ids(
    items: list[tuple[str, float]], budget_tokens: int, top_k: int | None
) -> None:
    chunks = [ChunkRef(f"c{i}", text, score) for i, (text, score) in enumerate(items)]
    budget = PackBudget(budget_tokens)
    batches = pack_batches(chunks, budget, top_k=top_k)

    ranked = sorted(chunks, key=lambda c: (-c.score, c.chunk_id))
    expected = ranked if top_k is None else ranked[:top_k]
    pieces = [c for b in batches for c in b]
    base_ids = list(dict.fromkeys(c.chunk_id.split("#p")[0] for c in pieces))
    assert base_ids == [c.chunk_id for c in expected]
    for chunk in expected:
        own = [p for p in pieces if p.chunk_id.split("#p")[0] == chunk.chunk_id]
        assert "".join(p.text for p in own) == chunk.text
    assert all(b and _batch_tokens(b) <= budget.input_tokens for b in batches)
