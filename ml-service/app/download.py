"""Download the configured models into MODEL_CACHE_DIR, then check they load offline.

`python -m app.download` is the one-shot `models-init` job: it runs with internet access and
writes the `hf-cache` volume, which `ml-service` then mounts read-only with MODELS_OFFLINE=1.
Exit codes: 0 all models ready; 1 a download or check failed; 2 misconfigured (offline mode set).
Every model is attempted even after one fails. Running it again is cheap: models already in the
cache are not downloaded twice. Models: `EMBEDDING_MODEL` (fastembed) and `NLI_MODEL` at
`NLI_MODEL_REVISION` (only its config, tokenizer and `onnx/model.onnx`, about 580 MB).
"""

import logging
import math
import os
from pathlib import Path

from app.embeddings import FastEmbedder, embed_texts
from app.nli import OnnxNliModel, fetch_nli_model, score_pairs
from app.settings import Settings

logger = logging.getLogger("ml_service.download")

PROBE_TEXT = "models-init check"
PROBE_PAIR = ("A man is eating pizza.", "A man eats something.")


def download_embedding_model(settings: Settings) -> int:
    """Download the embedding model, reload it offline and embed a probe; returns its dim."""
    FastEmbedder.load(
        settings.embedding_model,
        settings.model_cache_dir,
        offline=False,
        threads=settings.threads,
    )
    # The same offline load ml-service will do, so a cache it cannot use fails here instead.
    embedder = FastEmbedder.load(
        settings.embedding_model,
        settings.model_cache_dir,
        offline=True,
        threads=settings.threads,
    )
    [vector] = embed_texts(embedder, [PROBE_TEXT])
    if len(vector) != embedder.dim:
        raise RuntimeError(f"probe vector has {len(vector)} dims, expected {embedder.dim}")
    return embedder.dim


def download_nli_model(settings: Settings) -> str:
    """Download the NLI model, load it offline and score a probe pair; returns its labels."""
    fetch_nli_model(
        settings.nli_model,
        settings.model_cache_dir,
        revision=settings.nli_revision,
        offline=False,
    )
    # The same offline load ml-service will do, so a cache it cannot use fails here instead.
    model = OnnxNliModel.load(
        settings.nli_model,
        settings.model_cache_dir,
        revision=settings.nli_revision,
        offline=True,
        threads=settings.threads,
    )
    [scores] = score_pairs(model, [PROBE_PAIR])
    total = scores.p_entail + scores.p_contradict + scores.p_neutral
    if not math.isclose(total, 1.0, abs_tol=1e-4):
        raise RuntimeError(f"probe probabilities sum to {total}, expected 1")
    return ", ".join(model.labels)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        logger.error("invalid configuration: %s", exc)
        return 2
    if settings.models_offline or os.environ.get("HF_HUB_OFFLINE", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        logger.error("MODELS_OFFLINE / HF_HUB_OFFLINE is set: refusing to run the download job")
        return 2

    Path(settings.model_cache_dir).mkdir(parents=True, exist_ok=True)
    status = 0
    logger.info("downloading %s into %s", settings.embedding_model, settings.model_cache_dir)
    try:
        dim = download_embedding_model(settings)
    except Exception as exc:
        logger.error("embedding model %s: %s", settings.embedding_model, exc)
        status = 1
    else:
        logger.info("embedding model %s ready (dim %d)", settings.embedding_model, dim)

    nli = f"{settings.nli_model}@{settings.nli_revision or 'default branch'}"
    logger.info("downloading %s into %s", nli, settings.model_cache_dir)
    try:
        labels = download_nli_model(settings)
    except Exception as exc:
        logger.error("NLI model %s: %s", nli, exc)
        status = 1
    else:
        logger.info("NLI model %s ready (labels %s)", nli, labels)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
