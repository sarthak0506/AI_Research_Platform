"""Prompt-injection classification with an ONNX sequence classifier (ONNX Runtime + `tokenizers`).

The default model is `protectai/deberta-v3-base-prompt-injection-v2` (Apache-2.0; official ONNX
export under `onnx/`; labels 0 SAFE, 1 INJECTION; 512 tokens), pinned in `app.settings`. Its card
says it is English-only, does not detect jailbreaks, and that the project is archived: callers
combine its score with signatures and policy checks (ADR-0004).

A text longer than the model's window is scored as overlapping windows and gets the highest
window score: an instruction hidden at the end of a long page must not be diluted by the rest.
"""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt
import onnxruntime as ort
from huggingface_hub import snapshot_download
from tokenizers import Tokenizer

from app.embeddings import ModelLoadError

ONNX_DIR = "onnx"
REQUIRED_FILES = (f"{ONNX_DIR}/config.json", f"{ONNX_DIR}/tokenizer.json", f"{ONNX_DIR}/model.onnx")
OPTIONAL_FILES = (f"{ONNX_DIR}/tokenizer_config.json", f"{ONNX_DIR}/special_tokens_map.json")
INJECTION_LABEL = "injection"
SAFE_LABEL = "safe"
MAX_WINDOWS = 8
"""Windows scored per text; the rest of a very long text is not classified (callers chunk)."""
WINDOW_STRIDE = 64
"""Tokens shared by consecutive windows, so an instruction cut at a boundary is seen whole once."""
MICRO_BATCH = 4

_ONNX_INPUTS = frozenset({"input_ids", "attention_mask", "token_type_ids"})


class InjectionModel(Protocol):
    @property
    def model_name(self) -> str: ...

    def scores(self, texts: list[str]) -> list[float]:
        """P(injection) per text, in order. CPU-bound: call it from a worker thread."""
        ...


def softmax_column(logits: npt.NDArray[np.float64], column: int) -> npt.NDArray[np.float64]:
    shifted = np.exp(logits - logits.max(axis=1, keepdims=True))
    probs = shifted / shifted.sum(axis=1, keepdims=True)
    result: npt.NDArray[np.float64] = probs[:, column]
    return result


def windows(ids: Sequence[int], size: int, stride: int, limit: int) -> list[tuple[int, int]]:
    """(start, end) token ranges covering `ids` in windows of `size`, overlapping by `stride`."""
    if len(ids) <= size:
        return [(0, len(ids))]
    step = size - stride
    spans: list[tuple[int, int]] = []
    start = 0
    while start < len(ids) and len(spans) < limit:
        spans.append((start, min(start + size, len(ids))))
        if start + size >= len(ids):
            break
        start += step
    return spans


def fetch_injection_model(
    model_name: str, cache_dir: str, *, revision: str | None, offline: bool
) -> Path:
    at = f"{model_name}@{revision or 'default branch'}"
    try:
        snapshot = snapshot_download(
            model_name,
            revision=revision,
            cache_dir=cache_dir,
            allow_patterns=[*REQUIRED_FILES, *OPTIONAL_FILES],
            local_files_only=offline,
        )
    except Exception as exc:
        if offline:
            raise ModelLoadError(
                f"{at} is not in the model cache {cache_dir} and MODELS_OFFLINE=1 forbids "
                f"downloading it; run `python -m app.download` first. huggingface_hub said: {exc}"
            ) from exc
        raise ModelLoadError(f"could not download {at} into {cache_dir}: {exc}") from exc
    if not isinstance(snapshot, str):
        raise ModelLoadError(f"unexpected snapshot_download result for {at}")
    path = Path(snapshot)
    missing = [name for name in REQUIRED_FILES if not (path / name).is_file()]
    if missing:
        raise ModelLoadError(f"{at} has no {', '.join(missing)}")
    return path


def _injection_column(model_name: str, config: dict[str, Any]) -> tuple[int, int]:
    """(column of the injection label, number of labels) from config.json `id2label`."""
    id2label = config.get("id2label")
    if not isinstance(id2label, dict):
        raise ModelLoadError(f"{model_name} config.json has no id2label")
    labels = {int(k): str(v).lower() for k, v in id2label.items()}
    if set(labels.values()) != {SAFE_LABEL, INJECTION_LABEL}:
        raise ModelLoadError(
            f"{model_name} has labels {sorted(labels.values())}; expected SAFE and INJECTION"
        )
    return next(k for k, v in labels.items() if v == INJECTION_LABEL), len(labels)


class OnnxInjectionModel:
    def __init__(
        self,
        session: Any,
        tokenizer: Tokenizer,
        *,
        model_name: str,
        column: int,
        max_length: int,
        pad_id: int,
    ) -> None:
        self._session = session
        self._tokenizer = tokenizer
        self._model_name = model_name
        self._column = column
        self._max_length = max_length
        self._pad_id = pad_id
        self._inputs = [i.name for i in session.get_inputs()]
        cls_id, sep_id = tokenizer.token_to_id("[CLS]"), tokenizer.token_to_id("[SEP]")
        if cls_id is None or sep_id is None:
            raise ModelLoadError(f"{model_name} tokenizer has no [CLS]/[SEP] tokens")
        self._cls: int = cls_id
        self._sep: int = sep_id

    @property
    def model_name(self) -> str:
        return self._model_name

    @classmethod
    def load(
        cls,
        model_name: str,
        cache_dir: str,
        *,
        revision: str | None,
        offline: bool,
        threads: int | None,
    ) -> "OnnxInjectionModel":
        path = fetch_injection_model(model_name, cache_dir, revision=revision, offline=offline)
        config = json.loads((path / ONNX_DIR / "config.json").read_text(encoding="utf-8"))
        column, n_labels = _injection_column(model_name, config)
        max_length = int(min(512, config.get("max_position_embeddings") or 512))
        tokenizer = Tokenizer.from_file(str(path / ONNX_DIR / "tokenizer.json"))
        tokenizer.no_padding()
        tokenizer.no_truncation()  # windows() cuts long texts itself
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads or 0
        options.inter_op_num_threads = 1
        try:
            session = ort.InferenceSession(
                str(path / ONNX_DIR / "model.onnx"),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
        except Exception as exc:
            raise ModelLoadError(f"onnxruntime could not load {model_name}: {exc}") from exc
        inputs = {i.name for i in session.get_inputs()}
        if not {"input_ids", "attention_mask"} <= inputs <= _ONNX_INPUTS:
            raise ModelLoadError(f"{model_name} ONNX inputs {sorted(inputs)} are not supported")
        width = session.get_outputs()[0].shape[-1]
        if isinstance(width, int) and width != n_labels:
            raise ModelLoadError(f"{model_name} ONNX output has {width} logits, {n_labels} labels")
        pad_id = config.get("pad_token_id")
        return cls(
            session,
            tokenizer,
            model_name=model_name,
            column=column,
            max_length=max_length,
            pad_id=pad_id if isinstance(pad_id, int) else 0,
        )

    def scores(self, texts: list[str]) -> list[float]:
        encodings = self._tokenizer.encode_batch(texts, add_special_tokens=False)
        size = self._max_length - 2  # room for [CLS] and [SEP]
        pieces: list[list[int]] = []
        owner: list[int] = []
        for index, encoding in enumerate(encodings):
            ids = encoding.ids
            for start, end in windows(ids, size, WINDOW_STRIDE, MAX_WINDOWS):
                pieces.append([self._cls, *ids[start:end], self._sep])
                owner.append(index)
        probs = self._probabilities(pieces)
        best = [0.0] * len(texts)
        for index, p in zip(owner, probs, strict=True):
            best[index] = max(best[index], float(p))
        return best

    def _probabilities(self, pieces: list[list[int]]) -> npt.NDArray[np.float64]:
        out = np.zeros(len(pieces), dtype=np.float64)
        order = sorted(range(len(pieces)), key=lambda i: len(pieces[i]))
        for start in range(0, len(order), MICRO_BATCH):
            rows = order[start : start + MICRO_BATCH]
            logits = self._run([pieces[i] for i in rows]).astype(np.float64)
            out[rows] = softmax_column(logits, self._column)
        return out

    def _run(self, pieces: list[list[int]]) -> npt.NDArray[np.float32]:
        width = max(len(p) for p in pieces)
        shape = (len(pieces), width)
        arrays = {
            "input_ids": np.full(shape, self._pad_id, dtype=np.int64),
            "attention_mask": np.zeros(shape, dtype=np.int64),
            "token_type_ids": np.zeros(shape, dtype=np.int64),
        }
        for row, ids in enumerate(pieces):
            arrays["input_ids"][row, : len(ids)] = ids
            arrays["attention_mask"][row, : len(ids)] = 1
        feeds = {name: arrays[name] for name in self._inputs}
        return np.asarray(self._session.run(None, feeds)[0], dtype=np.float32)
