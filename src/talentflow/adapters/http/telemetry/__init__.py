"""The live event console: the signed-in Recruiter's telemetry events, newest first."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from talentflow.adapters.http.auth import SignedInRecruiter
from talentflow.adapters.http.pages import RecruiterPages
from talentflow.adapters.telemetry.console import figures, scoped_events, scorecard_figures

pages = RecruiterPages(__name__, label="Events")
SHOWN = 100


def configure_telemetry(app: FastAPI, path: Path) -> None:
  app.state.telemetry_path = path


def _render(request: Request, recruiter: SignedInRecruiter, template: str) -> HTMLResponse:
  path = getattr(request.app.state, "telemetry_path", None)
  if recruiter is None or not isinstance(path, Path):
    return pages.render(request, template, rows=None)
  rows = scoped_events(path, recruiter.scope)
  sections = (
    ("04 CV Screening figures", figures(rows)),
    ("07 Blind Scorecards figures", scorecard_figures(rows)),
  )
  return pages.render(request, template, rows=rows[:SHOWN], total=len(rows), sections=sections)


@pages.router.get("/")
async def home(request: Request, recruiter: SignedInRecruiter) -> HTMLResponse:
  return await run_in_threadpool(_render, request, recruiter, "home.html")


@pages.router.get("/live", name="telemetry_live")
async def live(request: Request, recruiter: SignedInRecruiter) -> HTMLResponse:
  """The part of the page htmx swaps in every few seconds."""
  return await run_in_threadpool(_render, request, recruiter, "_live.html")
