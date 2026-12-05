"""Process settings, read from the environment once at startup."""

from typing import Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from talentflow.adapters.identity.tokens import KeySet


class Settings(BaseSettings):
  """`RECRUITER_TOKEN_KEYS` and `GUEST_TOKEN_KEYS` are JWKS JSON, set together or not at all.

  With neither, the app starts and refuses every token.
  """

  model_config = SettingsConfigDict(env_ignore_empty=True)

  port: int = 8090
  recruiter_token_keys: KeySet | None = None
  guest_token_keys: KeySet | None = None

  @model_validator(mode="after")
  def token_keys_come_together(self) -> Self:
    if (self.recruiter_token_keys is None) != (self.guest_token_keys is None):
      raise ValueError("Set RECRUITER_TOKEN_KEYS and GUEST_TOKEN_KEYS together, or neither")
    return self
