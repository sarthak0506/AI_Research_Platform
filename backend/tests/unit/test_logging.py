from app.core.logging import REDACTED, redact_secrets


def test_sensitive_keys_are_redacted_recursively() -> None:
    event = {
        "event": "x",
        "password": "p",
        "api_key": "k",
        "nested": {"refresh_token": "t"},
        "email": "a@b.c",
    }
    out = redact_secrets(None, "info", event)
    assert out["password"] == REDACTED
    assert out["api_key"] == REDACTED
    assert out["nested"]["refresh_token"] == REDACTED
    assert out["email"] == "a@b.c"
