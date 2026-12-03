"""Process settings, read from the environment once at startup."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
  model_config = SettingsConfigDict(env_ignore_empty=True)

  port: int = 8090
