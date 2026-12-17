"""The Admin's Tenant page with its AI scoring switch, and the notice Recruiters see when off."""

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from talentflow.adapters.http.auth import AdminAuth
from talentflow.adapters.http.pages import AUTH_HEADERS, AdminPages
from talentflow.core.tenancy import AiScoringSwitch, Scope

admin_pages = AdminPages(__name__, label="Tenant")
SWITCH_VALUES = {"on": True, "off": False}


def configure_tenancy(app: FastAPI, ai_scoring: AiScoringSwitch) -> None:
  app.state.ai_scoring = ai_scoring


def _switch(request: Request) -> AiScoringSwitch | None:
  return getattr(request.app.state, "ai_scoring", None)


def ai_scoring_off(request: Request, scope: Scope | None) -> bool:
  """Whether a recruiter page shows the AI scoring notice: only when the switch says off."""
  switch = _switch(request)
  return switch is not None and scope is not None and not switch.enabled(scope)


@admin_pages.router.get("/", name="tenancy_admin_home")
def home(request: Request, admin: AdminAuth) -> HTMLResponse:
  switch = _switch(request)
  enabled = switch.enabled(admin.scope) if switch is not None else None
  return admin_pages.render(request, "home.html", ai_scoring_enabled=enabled)


@admin_pages.router.post("/ai-scoring")
async def switch_ai_scoring(request: Request, admin: AdminAuth) -> Response:
  switch = _switch(request)
  if switch is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS)
  async with request.form(max_files=0, max_fields=1, max_part_size=16) as form:
    values = form.getlist("ai_scoring")
  enabled = (
    SWITCH_VALUES.get(values[0]) if len(values) == 1 and isinstance(values[0], str) else None
  )
  if enabled is None:
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, headers=AUTH_HEADERS)
  await run_in_threadpool(switch.switch, admin.scope, admin.actor, enabled)
  return RedirectResponse(
    request.app.url_path_for("tenancy_admin_home"),
    status_code=status.HTTP_303_SEE_OTHER,
    headers=AUTH_HEADERS,
  )
