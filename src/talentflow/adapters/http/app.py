"""HTTP inbound adapter: the FastAPI application."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from talentflow import VERSION
from talentflow.adapters.http.auth import RefuseAllTokens
from talentflow.adapters.http.course import configure_course
from talentflow.adapters.http.course_security import CourseBrowser
from talentflow.adapters.http.pages import STATIC, discover, nav
from talentflow.core.identity import TokenVerifier


class HealthResponse(BaseModel):
  status: Literal["ok"]
  version: str


def create_app(
  *,
  tokens: TokenVerifier | None = None,
  course: CourseBrowser | None = None,
  lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
) -> FastAPI:
  """`tokens` backs `RecruiterAuth` and `ReviewerAuth`; without it every token is refused."""
  app = FastAPI(title="TalentFlow", version=VERSION, lifespan=lifespan)
  app.state.tokens = tokens or RefuseAllTokens()
  if course is not None:
    configure_course(app, course)

  @app.get("/health", tags=["health"])
  async def health() -> HealthResponse:
    """Liveness probe

    Static `200` with no dependency checks.
    """
    return HealthResponse(status="ok", version=VERSION)

  @app.get("/", include_in_schema=False)
  async def root() -> RedirectResponse:
    return RedirectResponse(nav()[0].href)

  app.mount("/static", StaticFiles(directory=STATIC), name="static")
  for pages in discover():
    app.include_router(pages.router)

  return app
