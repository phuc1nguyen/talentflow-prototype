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
