from pathlib import Path

import pytest
from app import download
from app.settings import DEFAULT_NLI_MODEL, DEFAULT_NLI_REVISION

from tests.conftest import model_cache_dir
from tests.test_model import MODEL


@pytest.mark.parametrize("variable", ["MODELS_OFFLINE", "HF_HUB_OFFLINE"])
def test_download_refuses_offline_mode(
    variable: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MODEL_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv(variable, "1")
    assert download.main() == 2
    assert list(tmp_path.iterdir()) == []


@pytest.mark.model
def test_download_job_exits_0_and_leaves_an_offline_loadable_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MODELS_OFFLINE", raising=False)
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.setenv("EMBEDDING_MODEL", MODEL)
    monkeypatch.delenv("NLI_MODEL", raising=False)
    monkeypatch.delenv("NLI_MODEL_REVISION", raising=False)
    monkeypatch.setenv("MODEL_CACHE_DIR", model_cache_dir())
    assert download.main() == 0
    assert any(Path(model_cache_dir()).rglob("*.onnx"))
    nli_repo = Path(model_cache_dir()) / ("models--" + DEFAULT_NLI_MODEL.replace("/", "--"))
    assert (nli_repo / "snapshots" / DEFAULT_NLI_REVISION / "onnx" / "model.onnx").is_file()
