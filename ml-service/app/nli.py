"""Natural-language inference with an ONNX cross-encoder (ONNX Runtime and `tokenizers`; no torch).

`score_pairs` owns the `/nli` contract for every NLI model: each text is cut to
`MAX_NLI_TEXT_CHARS` characters, the model must return one finite logit per label for every pair,
and the logits become softmax probabilities, mapped to entailment, contradiction and neutral by
the label names the model declares (so a model with another label order still scores correctly).

`OnnxNliModel` runs a Hugging Face repo that ships an ONNX export at `onnx/model.onnx`, such as
`cross-encoder/nli-deberta-v3-small` (labels from its `config.json` `id2label`: 0 contradiction,
1 entailment, 2 neutral). Each pair is encoded the way the model was trained, as one sequence
`[CLS] premise [SEP] hypothesis [SEP]` built by the tokenizer's own post-processor, and is cut to
the model's maximum length (512 tokens) by `fit_pair`: the premise is truncated first.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt
import onnxruntime as ort
from huggingface_hub import snapshot_download
from tokenizers import Encoding, Tokenizer

from app.embeddings import ModelLoadError
from app.schemas import MAX_NLI_TEXT_CHARS

ENTAILMENT, CONTRADICTION, NEUTRAL = "entailment", "contradiction", "neutral"
NLI_LABELS = frozenset({ENTAILMENT, CONTRADICTION, NEUTRAL})

ONNX_FILE = "onnx/model.onnx"
REQUIRED_FILES = ("config.json", "tokenizer.json", ONNX_FILE)
OPTIONAL_FILES = ("tokenizer_config.json",)
"""`snapshot_download` fetches only these files: the repo's other weights are not needed."""

MICRO_BATCH = 4
"""Pairs per ONNX Runtime call. Pairs are sorted by length first, so each call pads little.

Measured with the fp32 deberta-v3-small export and 2 threads, 32 pairs of 512 tokens peak at
about 1.4 GB resident in calls of four (2.1 GB in calls of eight, 3.3 GB in one call), for
about 10 % more time than calls of eight.
"""

_ONNX_INPUTS = frozenset({"input_ids", "attention_mask", "token_type_ids"})
_SANE_MAX_LENGTH = 100_000
"""tokenizer_config.json `model_max_length` above this is a placeholder for "no limit"."""


@dataclass(frozen=True)
class NliScores:
    p_entail: float
    p_contradict: float
    p_neutral: float


class NliModel(Protocol):
    @property
    def model_name(self) -> str: ...

    @property
    def labels(self) -> Sequence[str]:
        """The label of each logit column, lower case, e.g. ("contradiction", "entailment", ...)."""
        ...

    def logits(self, pairs: list[tuple[str, str]]) -> npt.ArrayLike:
        """Raw logits, one row of `len(labels)` per (premise, hypothesis) pair, in order."""
        ...


def cut_pairs(pairs: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(p[:MAX_NLI_TEXT_CHARS], h[:MAX_NLI_TEXT_CHARS]) for p, h in pairs]


def softmax(logits: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    shifted = np.exp(logits - logits.max(axis=1, keepdims=True))
    probs: npt.NDArray[np.float64] = shifted / shifted.sum(axis=1, keepdims=True)
    return probs


def label_columns(model_name: str, labels: Sequence[str]) -> dict[str, int]:
    """Column of each NLI label; raises unless the labels are exactly the three NLI labels."""
    columns = {label.lower(): i for i, label in enumerate(labels)}
    if len(labels) != len(NLI_LABELS) or set(columns) != NLI_LABELS:
        raise ModelLoadError(
            f"{model_name} has labels {list(labels)}; an NLI model needs exactly "
            f"{sorted(NLI_LABELS)}"
        )
    return columns


def score_pairs(model: NliModel, pairs: Sequence[tuple[str, str]]) -> list[NliScores]:
    """Cut, run the model and softmax. CPU-bound: call it from a worker thread."""
    columns = label_columns(model.model_name, model.labels)
    prepared = cut_pairs(pairs)
    logits = np.asarray(model.logits(prepared), dtype=np.float64)
    expected = (len(prepared), len(columns))
    if logits.shape != expected:
        raise RuntimeError(
            f"{model.model_name} returned logits of shape {logits.shape}, expected {expected}"
        )
    if not np.isfinite(logits).all():
        raise RuntimeError(f"{model.model_name} returned non-finite logits")
    probs = softmax(logits)
    return [
        NliScores(
            p_entail=float(row[columns[ENTAILMENT]]),
            p_contradict=float(row[columns[CONTRADICTION]]),
            p_neutral=float(row[columns[NEUTRAL]]),
        )
        for row in probs
    ]


def fit_pair(premise_tokens: int, hypothesis_tokens: int, budget: int) -> tuple[int, int]:
    """How many leading tokens of the premise and of the hypothesis to keep within `budget`.

    The premise is truncated first: a pair that is too long loses tokens from the end of the
    premise until it fits, but the premise keeps at least half the budget (all of itself when it
    is shorter). Only a hypothesis longer than what is left is cut as well, from its end.
    """
    if premise_tokens + hypothesis_tokens <= budget:
        return premise_tokens, hypothesis_tokens
    keep_premise = max(budget - hypothesis_tokens, min(premise_tokens, budget // 2))
    return keep_premise, budget - keep_premise


def _prefix(text: str, encoding: Encoding, keep: int) -> str:
    """`text` up to the end of its first `keep` tokens (`encoding` is the text's encoding)."""
    if keep >= len(encoding.ids) and not encoding.overflowing:
        return text
    if keep == 0:
        return ""
    return text[: encoding.offsets[keep - 1][1]]


def encode_pairs(
    tokenizer: Tokenizer, pairs: Sequence[tuple[str, str]], max_length: int
) -> list[Encoding]:
    """Token ids with the model's special tokens, at most `max_length` per pair.

    Each text is tokenized alone, `fit_pair` decides how many of its tokens to keep (premise
    first), and the text is cut at the end of its last kept token. The cut pair is then encoded
    with the tokenizer's own pair template and truncation (`longest_first` at `max_length`),
    which only trims the token or two by which re-tokenizing a word cut in half can differ.

    Cutting the text rather than the encodings matters: the tokenizer keeps every truncated-off
    piece as an "overflowing" encoding, and for a pair cut on both sides it builds every
    combination of the pieces (32 pairs of two 20 000-character texts took 9 s and 2 GB that way;
    cut first, 0.7 s and 33 MB).

    Sets the tokenizer's truncation to `max_length` (no padding: the caller pads per batch).
    """
    tokenizer.enable_truncation(max_length=max_length, strategy="longest_first")
    budget = max_length - tokenizer.num_special_tokens_to_add(is_pair=True)
    premises = tokenizer.encode_batch([p for p, _ in pairs], add_special_tokens=False)
    hypotheses = tokenizer.encode_batch([h for _, h in pairs], add_special_tokens=False)
    cut = []
    for (premise, hypothesis), p_enc, h_enc in zip(pairs, premises, hypotheses, strict=True):
        # Truncation caps each lone text at max_length tokens, more than the budget, so the
        # capped counts lead fit_pair to the same decision as the full ones would.
        keep_premise, keep_hypothesis = fit_pair(len(p_enc.ids), len(h_enc.ids), budget)
        cut.append(
            (_prefix(premise, p_enc, keep_premise), _prefix(hypothesis, h_enc, keep_hypothesis))
        )
    return tokenizer.encode_batch(cut, add_special_tokens=True)


def fetch_nli_model(
    model_name: str, cache_dir: str, *, revision: str | None, offline: bool
) -> Path:
    """The model's snapshot directory in `cache_dir`, downloading it first unless `offline`."""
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
                "downloading it; run `python -m app.download` (the models-init service) first. "
                f"huggingface_hub said: {exc}"
            ) from exc
        raise ModelLoadError(f"could not download {at} into {cache_dir}: {exc}") from exc
    if not isinstance(snapshot, str):  # only a dry run returns a list
        raise ModelLoadError(f"unexpected snapshot_download result for {at}")
    path = Path(snapshot)
    missing = [name for name in REQUIRED_FILES if not (path / name).is_file()]
    if missing:
        raise ModelLoadError(
            f"{at} has no {', '.join(missing)}; /nli needs an ONNX export at {ONNX_FILE}, "
            "a tokenizer.json and a config.json"
        )
    return path


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _max_length(config: dict[str, Any], tokenizer_config: dict[str, Any]) -> int:
    """The smaller of the tokenizer's `model_max_length` and the model's position limit."""
    limits = [
        value
        for value in (
            tokenizer_config.get("model_max_length"),
            config.get("max_position_embeddings"),
        )
        if isinstance(value, int | float) and 0 < value < _SANE_MAX_LENGTH
    ]
    if not limits:
        raise ModelLoadError("neither model_max_length nor max_position_embeddings is set")
    return int(min(limits))


def _labels(model_name: str, config: dict[str, Any]) -> tuple[str, ...]:
    id2label = config.get("id2label")
    if not isinstance(id2label, dict):
        raise ModelLoadError(f"{model_name} config.json has no id2label")
    try:
        by_id = {int(key): str(label).lower() for key, label in id2label.items()}
    except ValueError as exc:
        raise ModelLoadError(f"{model_name} config.json id2label is malformed: {exc}") from exc
    if sorted(by_id) != list(range(len(by_id))):
        raise ModelLoadError(f"{model_name} config.json id2label ids are not 0..n-1")
    labels = tuple(by_id[i] for i in range(len(by_id)))
    label_columns(model_name, labels)
    return labels


class OnnxNliModel:
    def __init__(
        self,
        session: Any,
        tokenizer: Tokenizer,
        *,
        model_name: str,
        labels: tuple[str, ...],
        max_length: int,
        pad_id: int,
    ) -> None:
        self._session = session
        self._tokenizer = tokenizer
        self._model_name = model_name
        self._labels = labels
        self._max_length = max_length
        self._pad_id = pad_id
        self._inputs = [i.name for i in session.get_inputs()]

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def labels(self) -> tuple[str, ...]:
        return self._labels

    @property
    def max_length(self) -> int:
        return self._max_length

    @classmethod
    def load(
        cls,
        model_name: str,
        cache_dir: str,
        *,
        revision: str | None,
        offline: bool,
        threads: int | None,
    ) -> "OnnxNliModel":
        """Load `model_name` at `revision` from `cache_dir`; download it first unless `offline`."""
        path = fetch_nli_model(model_name, cache_dir, revision=revision, offline=offline)
        config = _read_json(path / "config.json")
        labels = _labels(model_name, config)
        max_length = _max_length(config, _read_json(path / "tokenizer_config.json"))
        pad_id = config.get("pad_token_id")
        tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        tokenizer.no_padding()  # _run pads each micro-batch; encode_pairs sets the truncation

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads or 0  # 0: onnxruntime's default (all cores)
        options.inter_op_num_threads = 1
        try:
            session = ort.InferenceSession(
                str(path / ONNX_FILE), sess_options=options, providers=["CPUExecutionProvider"]
            )
        except Exception as exc:
            raise ModelLoadError(f"onnxruntime could not load {model_name}: {exc}") from exc
        inputs = {i.name for i in session.get_inputs()}
        if not {"input_ids", "attention_mask"} <= inputs <= _ONNX_INPUTS:
            raise ModelLoadError(f"{model_name} ONNX inputs {sorted(inputs)} are not supported")
        width = session.get_outputs()[0].shape[-1]
        if isinstance(width, int) and width != len(labels):
            raise ModelLoadError(f"{model_name} ONNX output has {width} logits, labels {labels}")
        return cls(
            session,
            tokenizer,
            model_name=model_name,
            labels=labels,
            max_length=max_length,
            pad_id=pad_id if isinstance(pad_id, int) else 0,
        )

    def encode(self, pairs: Sequence[tuple[str, str]]) -> list[Encoding]:
        return encode_pairs(self._tokenizer, pairs, self._max_length)

    def logits(self, pairs: list[tuple[str, str]]) -> npt.NDArray[np.float32]:
        encodings = self.encode(pairs)
        out = np.zeros((len(encodings), len(self._labels)), dtype=np.float32)
        order = sorted(range(len(encodings)), key=lambda i: len(encodings[i].ids))
        for start in range(0, len(order), MICRO_BATCH):
            rows = order[start : start + MICRO_BATCH]
            out[rows] = self._run([encodings[i] for i in rows])
        return out

    def _run(self, encodings: list[Encoding]) -> npt.NDArray[np.float32]:
        width = max(len(e.ids) for e in encodings)
        shape = (len(encodings), width)
        arrays = {
            "input_ids": np.full(shape, self._pad_id, dtype=np.int64),
            "attention_mask": np.zeros(shape, dtype=np.int64),
            "token_type_ids": np.zeros(shape, dtype=np.int64),
        }
        for row, encoding in enumerate(encodings):
            n = len(encoding.ids)
            arrays["input_ids"][row, :n] = encoding.ids
            arrays["attention_mask"][row, :n] = 1
            arrays["token_type_ids"][row, :n] = encoding.type_ids
        feeds = {name: arrays[name] for name in self._inputs}
        return np.asarray(self._session.run(None, feeds)[0], dtype=np.float32)
