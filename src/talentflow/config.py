"""Process settings, read from the environment once at startup."""

from pathlib import Path
from typing import Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from talentflow.adapters.identity.tokens import KeySet


class Settings(BaseSettings):
  """`RECRUITER_TOKEN_KEYS`, `GUEST_TOKEN_KEYS` and `ADMIN_TOKEN_KEYS` are JWKS JSON, set together
  or not at all.

  Serving the app needs all three, `DATABASE_URL`, `GUEST_SIGNING_KEY_PATH`, and
  `RECRUITER_SIGNING_KEY_PATH` and `ADMIN_SIGNING_KEY_PATH`, the keys the sign-in page signs demo
  accounts' tokens with; the worker needs only
  `DATABASE_URL`. Both append usage events to `TELEMETRY_PATH`, one JSON line each.
  `OPENROUTER_API_KEY` offers the real model for Sample CVs below Confidentiality Tier 3, within
  the real-model allowance: `REAL_MODEL_DAILY_PER_VISITOR` runs per visitor and
  `REAL_MODEL_DAILY_TOTAL` across all visitors each UTC day. A visitor is an HMAC of the client
  address and the day under `VISITOR_HASH_KEY`; without it each process makes a random key, so a
  restart counts every visitor afresh.
  """

  model_config = SettingsConfigDict(env_ignore_empty=True, hide_input_in_errors=True)

  port: int = 8090
  host: str = "0.0.0.0"
  database_url: SecretStr | None = None
  guest_signing_key_path: Path | None = None
  recruiter_signing_key_path: Path | None = None
  admin_signing_key_path: Path | None = None
  recruiter_token_keys: KeySet | None = None
  guest_token_keys: KeySet | None = None
  admin_token_keys: KeySet | None = None
  telemetry_path: Path = Path(".data/telemetry.jsonl")
  openrouter_api_key: SecretStr | None = None
  openrouter_model: str = "deepseek/deepseek-v4.1-flash-1017"
  openrouter_spend_limit_usd: float = Field(default=1.0, gt=0, allow_inf_nan=False)
  real_model_daily_per_visitor: int = Field(default=5, ge=0)
  real_model_daily_total: int = Field(default=100, ge=0)
  visitor_hash_key: SecretStr | None = None

  @model_validator(mode="after")
  def token_keys_come_together(self) -> Self:
    key_sets = (self.recruiter_token_keys, self.guest_token_keys, self.admin_token_keys)
    if len({key_set is None for key_set in key_sets}) > 1:
      raise ValueError(
        "Set RECRUITER_TOKEN_KEYS, GUEST_TOKEN_KEYS and ADMIN_TOKEN_KEYS together, or none"
      )
    return self
