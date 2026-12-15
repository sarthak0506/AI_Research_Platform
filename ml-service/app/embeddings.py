"""Text embeddings with fastembed (ONNX Runtime on CPU; no torch).

`embed_texts` owns the `/embed` contract for every embedder: texts are cut to `MAX_TEXT_CHARS`,
the output must be one finite `dim`-long vector per text, and vectors are L2-normalised here even
though fastembed already normalises bge output, so the guarantee does not depend on the model.
"""

from collections.abc import Sequence
from typing import Protocol

import numpy as np
import numpy.typing as npt
from fastembed import TextEmbedding

from app.schemas import MAX_TEXT_CHARS


class ModelLoadError(RuntimeError):
    """The model could not be loaded; the message is shown as the readiness reason."""


class Embedder(Protocol):
    @property
    def model_name(self) -> str: ...

    @property
    def dim(self) -> int: ...

    def embed(self, texts: list[str]) -> npt.ArrayLike:
        """One raw (not necessarily normalised) vector per text, in order."""
        ...


class FastEmbedder:
    def __init__(self, model: TextEmbedding, model_name: str, dim: int) -> None:
        self._model = model
        self._model_name = model_name
        self._dim = dim

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dim(self) -> int:
        return self._dim

    @classmethod
    def load(
        cls, model_name: str, cache_dir: str, *, offline: bool, threads: int | None
    ) -> "FastEmbedder":
        """Load `model_name` from `cache_dir`, downloading it first unless `offline`."""
        supported = {str(m["model"]).lower() for m in TextEmbedding.list_supported_models()}
        if model_name.lower() not in supported:
            raise ModelLoadError(f"{model_name} is not a fastembed text embedding model")
        try:
            model = TextEmbedding(
                model_name=model_name,
                cache_dir=cache_dir,
                threads=threads,
                local_files_only=offline,
            )
        except Exception as exc:
            if offline:
                raise ModelLoadError(
                    f"{model_name} is not in the model cache {cache_dir} and MODELS_OFFLINE=1 "
                    "forbids downloading it; run `python -m app.download` (the models-init "
                    f"service) first. fastembed said: {exc}"
                ) from exc
            raise ModelLoadError(f"could not load {model_name} into {cache_dir}: {exc}") from exc
        return cls(model, model_name, model.embedding_size)

    def embed(self, texts: list[str]) -> npt.NDArray[np.float32]:
        rows = list(self._model.embed(texts, batch_size=max(len(texts), 1)))
        return np.asarray(rows, dtype=np.float32)


def truncate_texts(texts: Sequence[str]) -> list[str]:
    return [text[:MAX_TEXT_CHARS] for text in texts]


def l2_normalize(matrix: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    normalized: npt.NDArray[np.float32] = (matrix / np.maximum(norms, 1e-12)).astype(
        np.float32, copy=False
    )
    return normalized


def embed_texts(embedder: Embedder, texts: Sequence[str]) -> list[list[float]]:
    """Truncate, embed and L2-normalise. CPU-bound: call it from a worker thread."""
    prepared = truncate_texts(texts)
    matrix = np.asarray(embedder.embed(prepared), dtype=np.float32)
    expected = (len(prepared), embedder.dim)
    if matrix.shape != expected:
        raise RuntimeError(
            f"{embedder.model_name} returned an array of shape {matrix.shape}, expected {expected}"
        )
    if not np.isfinite(matrix).all():
        raise RuntimeError(f"{embedder.model_name} returned non-finite values")
    vectors: list[list[float]] = l2_normalize(matrix).tolist()
    return vectors
