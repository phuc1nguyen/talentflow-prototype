"""Process settings, read from the environment once at startup."""

from pathlib import Path
from typing import Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from talentflow.adapters.identity.tokens import KeySet


class Settings(BaseSettings):
  """`RECRUITER_TOKEN_KEYS` and `GUEST_TOKEN_KEYS` are JWKS JSON, set together or not at all.

  With neither, the app starts and refuses every token.
  """

  model_config = SettingsConfigDict(env_ignore_empty=True, hide_input_in_errors=True)

  port: int = 8090
  host: str = "0.0.0.0"
  database_url: SecretStr | None = None
  guest_signing_key_path: Path | None = None
  local_demo_mode: bool = False
  recruiter_token_keys: KeySet | None = None
  guest_token_keys: KeySet | None = None

  @model_validator(mode="after")
  def token_keys_come_together(self) -> Self:
    if (self.recruiter_token_keys is None) != (self.guest_token_keys is None):
      raise ValueError("Set RECRUITER_TOKEN_KEYS and GUEST_TOKEN_KEYS together, or neither")
    if self.local_demo_mode:
      if self.host != "127.0.0.1":
        raise ValueError("Local demo mode requires HOST=127.0.0.1")
      if not 1 <= self.port <= 65535:
        raise ValueError("Local demo mode requires a fixed HTTP port")
      if not (self.database_url and self.guest_signing_key_path and self.recruiter_token_keys):
        raise ValueError("Local demo mode requires the database URL and both signing key families")
    return self
