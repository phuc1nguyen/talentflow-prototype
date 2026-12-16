"""Settings and the composition root: token keys are never half set, and serving needs them all."""

from pathlib import Path

import pytest
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from pydantic import SecretStr, ValidationError
from support import TokenKeys

from talentflow.__main__ import build_app
from talentflow.adapters.identity.tokens import SigningKey
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.config import Settings


@pytest.fixture(autouse=True)
def no_settings(monkeypatch: pytest.MonkeyPatch) -> None:
  for name in (
    "RECRUITER_TOKEN_KEYS",
    "GUEST_TOKEN_KEYS",
    "HOST",
    "DATABASE_URL",
    "GUEST_SIGNING_KEY_PATH",
    "RECRUITER_SIGNING_KEY_PATH",
  ):
    monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("only", ["RECRUITER_TOKEN_KEYS", "GUEST_TOKEN_KEYS"])
def test_one_key_set_without_the_other_stops_startup(
  monkeypatch: pytest.MonkeyPatch, token_keys: TokenKeys, only: str
) -> None:
  monkeypatch.setenv(only, token_keys.recruiter.key_set().model_dump_json())

  with pytest.raises(ValidationError, match="together, or neither"):
    Settings()


def test_serving_needs_the_database(token_keys: TokenKeys) -> None:
  settings = Settings(
    recruiter_token_keys=token_keys.recruiter.key_set(),
    guest_token_keys=token_keys.guest.key_set(),
  )

  with pytest.raises(ValueError, match="DATABASE_URL"):
    build_app(settings, MemorySink())


def test_serving_needs_the_token_keys_and_both_signing_keys() -> None:
  settings = Settings(database_url=SecretStr("postgresql://app@127.0.0.1:1/talentflow"))

  with pytest.raises(ValueError, match="RECRUITER_SIGNING_KEY_PATH and GUEST_SIGNING_KEY_PATH"):
    build_app(settings, MemorySink())


def pem(path: Path, key: SigningKey) -> Path:
  path.write_bytes(key.private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
  return path


@pytest.mark.parametrize("stray", ["guest", "recruiter"])
def test_each_signing_key_must_match_its_key_set(
  token_keys: TokenKeys, tmp_path: Path, stray: str
) -> None:
  keys = {"guest": token_keys.guest, "recruiter": token_keys.recruiter, stray: SigningKey()}
  settings = Settings(
    database_url=SecretStr("postgresql://app@127.0.0.1:1/talentflow"),
    recruiter_token_keys=token_keys.recruiter.key_set(),
    guest_token_keys=token_keys.guest.key_set(),
    guest_signing_key_path=pem(tmp_path / "guest.pem", keys["guest"]),
    recruiter_signing_key_path=pem(tmp_path / "recruiter.pem", keys["recruiter"]),
  )

  with pytest.raises(ValueError, match=f"must match {stray.upper()}_TOKEN_KEYS"):
    build_app(settings, MemorySink())
