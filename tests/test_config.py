"""Settings and the composition root: token keys are optional, but never half set."""

from datetime import timedelta

import pytest
from pydantic import ValidationError
from support import TokenKeys

from talentflow.__main__ import token_verifier
from talentflow.adapters.identity.tokens import sign_recruiter
from talentflow.config import Settings
from talentflow.core.identity import Rejection
from talentflow.core.tenancy import ConfidentialityTier, RecruiterScope, TenantId

SCOPE = RecruiterScope(
  tenant=TenantId("ten_carbon_bank"), pods=frozenset(), clearance=ConfidentialityTier.standard
)


@pytest.fixture(autouse=True)
def no_token_keys(monkeypatch: pytest.MonkeyPatch) -> None:
  monkeypatch.delenv("RECRUITER_TOKEN_KEYS", raising=False)
  monkeypatch.delenv("GUEST_TOKEN_KEYS", raising=False)
  monkeypatch.delenv("HOST", raising=False)
  monkeypatch.delenv("DATABASE_URL", raising=False)
  monkeypatch.delenv("GUEST_SIGNING_KEY_PATH", raising=False)
  monkeypatch.delenv("LOCAL_DEMO_MODE", raising=False)


def test_without_token_keys_every_token_is_refused(token_keys: TokenKeys) -> None:
  token = sign_recruiter(token_keys.recruiter, SCOPE, lifetime=timedelta(hours=1))

  assert token_verifier(Settings()).recruiter(token) is Rejection.unknown_key


def test_token_keys_from_the_environment_verify_tokens(
  monkeypatch: pytest.MonkeyPatch, token_keys: TokenKeys
) -> None:
  monkeypatch.setenv("RECRUITER_TOKEN_KEYS", token_keys.recruiter.key_set().model_dump_json())
  monkeypatch.setenv("GUEST_TOKEN_KEYS", token_keys.guest.key_set().model_dump_json())
  token = sign_recruiter(token_keys.recruiter, SCOPE, lifetime=timedelta(hours=1))

  assert token_verifier(Settings()).recruiter(token) == SCOPE


@pytest.mark.parametrize("only", ["RECRUITER_TOKEN_KEYS", "GUEST_TOKEN_KEYS"])
def test_one_key_set_without_the_other_stops_startup(
  monkeypatch: pytest.MonkeyPatch, token_keys: TokenKeys, only: str
) -> None:
  monkeypatch.setenv(only, token_keys.recruiter.key_set().model_dump_json())

  with pytest.raises(ValidationError, match="together, or neither"):
    Settings()


def test_default_settings_leave_the_course_runtime_disabled() -> None:
  settings = Settings()

  assert not settings.local_demo_mode
  assert settings.host == "0.0.0.0"
  assert settings.database_url is None
  assert settings.guest_signing_key_path is None


def test_course_runtime_requires_the_literal_loopback_listener() -> None:
  with pytest.raises(ValidationError, match=r"HOST=127\.0\.0\.1"):
    Settings(local_demo_mode=True, host="localhost")


def test_course_runtime_requires_paired_keys_and_database() -> None:
  with pytest.raises(ValidationError, match="database URL and both signing key families"):
    Settings(local_demo_mode=True, host="127.0.0.1")
