"""The live event console: the signed-in Recruiter's telemetry events, or for the Tenant's Admin
every event of its Tenant, newest first."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from talentflow.adapters.http.auth import AdminAuth, SignedInRecruiter
from talentflow.adapters.http.pages import AdminPages, RecruiterPages
from talentflow.adapters.telemetry.console import figures, scoped_events, scorecard_figures
from talentflow.core.tenancy import AdminScope, RecruiterScope

pages = RecruiterPages(__name__, label="Events")
admin_pages = AdminPages(__name__, label="Events")
SHOWN = 100


def configure_telemetry(app: FastAPI, path: Path) -> None:
  app.state.telemetry_path = path


def _console(
  request: Request, scope: RecruiterScope | AdminScope | None, live: str
) -> dict[str, object]:
  path = getattr(request.app.state, "telemetry_path", None)
  if scope is None or not isinstance(path, Path):
    return {"rows": None, "live_url": request.app.url_path_for(live)}
  rows = scoped_events(path, scope)
  sections = (
    ("04 CV Screening figures", figures(rows)),
    ("07 Blind Scorecards figures", scorecard_figures(rows)),
  )
  return {
    "rows": rows[:SHOWN],
    "total": len(rows),
    "sections": sections,
    "live_url": request.app.url_path_for(live),
  }


def _render(request: Request, recruiter: SignedInRecruiter, template: str) -> HTMLResponse:
  scope = recruiter.scope if recruiter is not None else None
  return pages.render(request, template, **_console(request, scope, "telemetry_live"))


@pages.router.get("/")
async def home(request: Request, recruiter: SignedInRecruiter) -> HTMLResponse:
  return await run_in_threadpool(_render, request, recruiter, "home.html")


@pages.router.get("/live", name="telemetry_live")
async def live(request: Request, recruiter: SignedInRecruiter) -> HTMLResponse:
  """The part of the page htmx swaps in every few seconds."""
  return await run_in_threadpool(_render, request, recruiter, "_live.html")


def _render_admin(request: Request, admin: AdminAuth, template: str) -> HTMLResponse:
  return admin_pages.render(
    request, template, **_console(request, admin.scope, "telemetry_admin_live")
  )


@admin_pages.router.get("/")
async def admin_home(request: Request, admin: AdminAuth) -> HTMLResponse:
  return await run_in_threadpool(_render_admin, request, admin, "home.html")


@admin_pages.router.get("/live", name="telemetry_admin_live")
async def admin_live(request: Request, admin: AdminAuth) -> HTMLResponse:
  return await run_in_threadpool(_render_admin, request, admin, "_live.html")
