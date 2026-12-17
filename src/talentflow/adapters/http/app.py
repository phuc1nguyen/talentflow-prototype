"""HTTP inbound adapter: the FastAPI application."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from talentflow import VERSION
from talentflow.adapters.http import sign_in
from talentflow.adapters.http.auth import RefuseAllTokens
from talentflow.adapters.http.pages import STATIC, admin_nav, discover, nav
from talentflow.adapters.identity.tokens import SigningKey
from talentflow.core.identity import TokenVerifier


class HealthResponse(BaseModel):
  status: Literal["ok"]
  version: str


def create_app(
  *,
  tokens: TokenVerifier | None = None,
  recruiter_key: SigningKey | None = None,
  admin_key: SigningKey | None = None,
  lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
) -> FastAPI:
  """`tokens` backs `RecruiterAuth`, `AdminAuth` and the guest dependencies; without it every token
  is refused.

  `recruiter_key` and `admin_key` sign the token of the demo account picked at sign-in; without
  the key for its kind, picking one answers 503."""
  app = FastAPI(title="TalentFlow", version=VERSION, lifespan=lifespan)
  app.state.tokens = tokens or RefuseAllTokens()
  app.state.recruiter_key = recruiter_key
  app.state.admin_key = admin_key

  @app.get("/health", tags=["health"])
  async def health() -> HealthResponse:
    """Liveness probe

    Static `200` with no dependency checks.
    """
    return HealthResponse(status="ok", version=VERSION)

  @app.get("/", include_in_schema=False)
  async def root() -> RedirectResponse:
    return RedirectResponse(nav()[0].href)

  @app.get("/admin/", include_in_schema=False)
  async def admin_root() -> RedirectResponse:
    return RedirectResponse(admin_nav()[0].href)

  app.mount("/static", StaticFiles(directory=STATIC), name="static")
  app.include_router(sign_in.router)
  for pages in discover():
    app.include_router(pages.router)

  return app
