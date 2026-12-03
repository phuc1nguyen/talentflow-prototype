"""HTTP inbound adapter: the FastAPI application."""

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

from talentflow import VERSION


class HealthResponse(BaseModel):
  status: Literal["ok"]
  version: str


def create_app() -> FastAPI:
  app = FastAPI(title="TalentFlow", version=VERSION)

  @app.get("/health", tags=["health"])
  async def health() -> HealthResponse:
    """Liveness probe

    Static `200` with no dependency checks.
    """
    return HealthResponse(status="ok", version=VERSION)

  return app
