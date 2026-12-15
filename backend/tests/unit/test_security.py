import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from app.core.security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    hash_token,
    new_refresh_token,
    verify_password,
)

SECRET = "s" * 64


def test_password_hash_roundtrip_uses_argon2() -> None:
    hashed = hash_password("correct horse battery")
    assert hashed.startswith("$argon2")
    assert verify_password("correct horse battery", hashed)
    assert not verify_password("wrong password!!", hashed)


def test_verify_password_rejects_garbage_hash() -> None:
    assert not verify_password("x", "not-a-hash")


def test_access_token_roundtrip() -> None:
    user_id = uuid.uuid4()
    token = create_access_token(user_id, "admin", SECRET, "HS256", timedelta(minutes=15))
    claims = decode_access_token(token, SECRET, "HS256")
    assert claims.user_id == user_id
    assert claims.role == "admin"


def test_expired_access_token_is_rejected() -> None:
    past = datetime.now(UTC) - timedelta(hours=1)
    token = create_access_token(uuid.uuid4(), "user", SECRET, "HS256", timedelta(minutes=15), past)
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, SECRET, "HS256")


def test_token_signed_with_other_secret_is_rejected() -> None:
    token = create_access_token(uuid.uuid4(), "user", "o" * 64, "HS256", timedelta(minutes=5))
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, SECRET, "HS256")


def test_alg_none_token_is_rejected() -> None:
    claims = {
        "sub": str(uuid.uuid4()),
        "type": "access",
        "iss": "researchos",
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(minutes=5),
    }
    token = jwt.encode(claims, key=None, algorithm="none")
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, SECRET, "HS256")


def test_refresh_tokens_are_random_and_hashed() -> None:
    a, b = new_refresh_token(), new_refresh_token()
    assert a != b
    assert len(a) >= 64
    assert hash_token(a) != a
    assert len(hash_token(a)) == 64
