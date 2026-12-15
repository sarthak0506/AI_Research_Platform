from pathlib import Path

import pytest
from app.core.config_files import ConfigError, env_references, load_yaml_config


def _write(tmp_path: Path, text: str, name: str = "c.yaml") -> Path:
    path = tmp_path / name
    path.write_text(text)
    return path


def test_whole_reference_to_integer_becomes_int(tmp_path: Path) -> None:
    cfg = load_yaml_config(_write(tmp_path, 'rpm: "${Q}"\n'), {"Q": "10"})
    assert cfg == {"rpm": 10}


def test_whole_reference_to_decimal_becomes_float(tmp_path: Path) -> None:
    cfg = load_yaml_config(_write(tmp_path, 'p: "${P}"\n'), {"P": "0.5"})
    assert cfg == {"p": 0.5}


def test_whole_reference_to_model_id_stays_string(tmp_path: Path) -> None:
    cfg = load_yaml_config(_write(tmp_path, 'm: "${M}"\n'), {"M": "groq/openai/gpt-oss-120b"})
    assert cfg == {"m": "groq/openai/gpt-oss-120b"}


def test_boolean_like_values_stay_strings(tmp_path: Path) -> None:
    path = _write(tmp_path, 'a: "${A}"\nb: "${B}"\n')
    assert load_yaml_config(path, {"A": "on", "B": "true"}) == {"a": "on", "b": "true"}


def test_embedded_reference_is_text_substitution(tmp_path: Path) -> None:
    cfg = load_yaml_config(_write(tmp_path, 'x: "a-${A}-b"\n'), {"A": "10"})
    assert cfg == {"x": "a-10-b"}


def test_nested_lists_and_mappings_are_interpolated(tmp_path: Path) -> None:
    cfg = load_yaml_config(_write(tmp_path, 'x:\n  - y: "${A}"\n'), {"A": "1"})
    assert cfg == {"x": [{"y": 1}]}


def test_empty_value_stays_empty_string(tmp_path: Path) -> None:
    assert load_yaml_config(_write(tmp_path, 'e: "${E}"\n'), {"E": ""}) == {"e": ""}


def test_missing_variables_are_all_reported(tmp_path: Path) -> None:
    path = _write(tmp_path, 'a: "${A}"\nb: ["${B}"]\n', name="llm.yaml")
    with pytest.raises(ConfigError) as exc:
        load_yaml_config(path, {})
    message = str(exc.value)
    assert "A, B" in message
    assert "llm.yaml" in message


def test_non_mapping_document_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_yaml_config(_write(tmp_path, "- 1\n- 2\n"), {})


def test_env_references_lists_each_name_once(tmp_path: Path) -> None:
    path = _write(tmp_path, 'a: "${A} ${B}"\nc: "${A}"\n')
    assert env_references(path) == {"A", "B"}
