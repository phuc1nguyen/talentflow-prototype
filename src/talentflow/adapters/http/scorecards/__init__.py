"""Recruiter pages for Panels: create one with a scorecard grant per Reviewer, follow it, close it
early, and record its Debrief once revealed."""

import secrets
from collections.abc import Mapping

from fastapi import HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from talentflow.adapters.http.auth import RecruiterAuth, SignedInRecruiter, set_browser_cookie
from talentflow.adapters.http.pages import RecruiterPages
from talentflow.adapters.http.scorecards.guest import guest as guest
from talentflow.adapters.http.scorecards.wiring import Scorecards, scorecards_of
from talentflow.adapters.http.scorecards.wiring import configure_scorecards as configure_scorecards
from talentflow.adapters.identity.tokens import sign_scorecard_guest
from talentflow.core.identity import GUEST_REVIEW_LINK_LIFETIME_MAX, Recruiter
from talentflow.core.scorecards.model import (
  CloseFailure,
  CreatedPanel,
  CreateFailure,
  Debrief,
  DebriefFailure,
  DebriefId,
  Decision,
  OperationKey,
  PanelId,
  PanelView,
  Reason,
  Revealed,
)
from talentflow.core.tenancy import AssignmentScope, CandidateId, SourceShortlistId

pages = RecruiterPages(__name__, label="Scorecards")
# Names the Panel just created, so its Reviewer links show on the next page view and never again.
NEW_PANEL_COOKIE = "talentflow_new_panel"
NEW_PANEL_SECONDS = 300
CREATE_FIELDS = frozenset({"operation_key", "candidate", "reviewers"})
DEBRIEF_FIELDS = frozenset({"decision", "reason", "supersedes"})
CREATE_ERRORS = {
  CreateFailure.no_rubric: "This Requisition has no Rubric yet, so it cannot have a Panel.",
  CreateFailure.conflict: "This form was already used for another Panel. Fill it in again.",
}


def _wiring(request: Request) -> Scorecards:
  scorecards = scorecards_of(request)
  if scorecards is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND)
  return scorecards


def _field(form: FormData, name: str) -> str:
  values = form.getlist(name)
  return values[0] if len(values) == 1 and isinstance(values[0], str) else ""


@pages.router.get("/")
def home(request: Request, recruiter: SignedInRecruiter) -> HTMLResponse:
  scorecards = scorecards_of(request)
  if scorecards is None or recruiter is None:
    return pages.render(request, "home.html", panels=None)
  return pages.render(request, "home.html", panels=scorecards.panels.list(recruiter.scope))


def _new_form(
  request: Request,
  scorecards: Scorecards,
  recruiter: Recruiter,
  *,
  entered: Mapping[str, str] | None = None,
  error: str | None = None,
  code: int = status.HTTP_200_OK,
) -> HTMLResponse:
  response = pages.render(
    request,
    "new.html",
    candidates=scorecards.sources.candidates(recruiter.scope),
    operation_key=secrets.token_hex(16),
    entered=entered or {},
    error=error,
  )
  response.status_code = code
  return response


@pages.router.get("/new")
def new(request: Request, recruiter: RecruiterAuth) -> HTMLResponse:
  return _new_form(request, _wiring(request), recruiter)


def _created(
  scorecards: Scorecards, recruiter: Recruiter, form: Mapping[str, str]
) -> CreatedPanel | str:
  """The Panel, or what the Recruiter must fix in the form."""
  try:
    operation = OperationKey(form.get("operation_key", ""))
    source, revision, candidate = form.get("candidate", "").split("|")
    if not (revision.isascii() and revision.isdecimal() and len(revision) <= 10):
      raise ValueError
    picked = scorecards.sources.get(
      recruiter.scope, SourceShortlistId(source), int(revision), CandidateId(candidate)
    )
  except ValueError:
    return "Pick a Candidate from the list."
  if picked is None:
    return "That Candidate is no longer on an approved Shortlist you can see."
  labels = tuple(line.strip() for line in form.get("reviewers", "").splitlines() if line.strip())
  try:
    created = scorecards.panels.create(
      recruiter.scope,
      recruiter.actor,
      picked,
      labels,
      GUEST_REVIEW_LINK_LIFETIME_MAX,
      operation,
    )
  except ValueError:
    return "Name at least one Reviewer, one per line, each different and up to 80 characters."
  return created if isinstance(created, CreatedPanel) else CREATE_ERRORS[created]


@pages.router.post("/")
async def create(request: Request, recruiter: RecruiterAuth) -> Response:
  scorecards = _wiring(request)
  async with request.form(max_files=0, max_fields=len(CREATE_FIELDS)) as form:
    entered = {name: _field(form, name) for name in CREATE_FIELDS}
  created = await run_in_threadpool(_created, scorecards, recruiter, entered)
  if isinstance(created, str):
    code = status.HTTP_422_UNPROCESSABLE_CONTENT
    return await run_in_threadpool(
      _new_form, request, scorecards, recruiter, entered=entered, error=created, code=code
    )
  panel = created.panel.value
  response = RedirectResponse(f"/scorecards/{panel}", status.HTTP_303_SEE_OTHER)
  set_browser_cookie(request, response, NEW_PANEL_COOKIE, panel, max_age=NEW_PANEL_SECONDS)
  return response


def _panel_id(panel: str) -> PanelId:
  try:
    return PanelId(panel)
  except ValueError:
    raise HTTPException(status.HTTP_404_NOT_FOUND) from None


def _view(scorecards: Scorecards, recruiter: Recruiter, panel: str) -> PanelView:
  view = scorecards.panels.view(recruiter.scope, recruiter.actor, _panel_id(panel))
  if view is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND)
  return view


def _links(
  request: Request, scorecards: Scorecards, recruiter: Recruiter, view: PanelView
) -> dict[str, str]:
  """Each Reviewer's link, signed as it was issued: the grant's own issue and expiry times."""
  return {
    assignment.reviewer_label: str(
      request.url_for(
        "guest_scorecard",
        token=sign_scorecard_guest(
          scorecards.guest_key,
          AssignmentScope(recruiter.scope.tenant, assignment.id),
          issued_at=view.created_at,
          lifetime=assignment.expires_at - view.created_at,
        ),
      )
    )
    for assignment in view.assignments
  }


def _render_panel(
  request: Request,
  scorecards: Scorecards,
  recruiter: Recruiter,
  view: PanelView,
  *,
  error: str | None = None,
  code: int = status.HTTP_200_OK,
) -> HTMLResponse:
  owner = view.owner == recruiter.actor
  new_panel = request.cookies.get(NEW_PANEL_COOKIE) == view.id.value
  links = (
    _links(request, scorecards, recruiter, view)
    if new_panel and owner and view.reveal is None
    else {}
  )
  revealed = view.revealed if isinstance(view.revealed, Revealed) else None
  response = pages.render(
    request,
    "panel.html",
    view=view,
    owner=owner,
    links=links,
    revealed=revealed,
    labels={assignment.id: assignment.reviewer_label for assignment in view.assignments},
    error=error,
  )
  response.status_code = code
  if new_panel:
    response.delete_cookie(NEW_PANEL_COOKIE, httponly=True, samesite="strict")
  return response


@pages.router.get("/{panel}")
def panel(request: Request, panel: str, recruiter: RecruiterAuth) -> HTMLResponse:
  scorecards = _wiring(request)
  return _render_panel(request, scorecards, recruiter, _view(scorecards, recruiter, panel))


def _back(panel: PanelId) -> RedirectResponse:
  return RedirectResponse(f"/scorecards/{panel.value}", status.HTTP_303_SEE_OTHER)


@pages.router.post("/{panel}/close")
async def close(request: Request, panel: str, recruiter: RecruiterAuth) -> Response:
  scorecards, panel_id = _wiring(request), _panel_id(panel)
  closed = await run_in_threadpool(
    scorecards.panels.close, recruiter.scope, recruiter.actor, panel_id
  )
  if closed is CloseFailure.not_owner:
    raise HTTPException(status.HTTP_403_FORBIDDEN)
  if closed is CloseFailure.unavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND)
  return _back(panel_id)


def _same_debrief(view: PanelView, actor: Recruiter, wanted: tuple[Decision, Reason]) -> bool:
  """Whether the current Debrief is this very form, sent twice."""
  if not isinstance(view.revealed, Revealed) or view.revealed.current_debrief is None:
    return False
  current = view.revealed.current_debrief
  return (current.decision, current.reason, current.actor) == (*wanted, actor.actor)


@pages.router.post("/{panel}/debrief")
async def debrief(request: Request, panel: str, recruiter: RecruiterAuth) -> Response:
  scorecards = _wiring(request)
  view = await run_in_threadpool(_view, scorecards, recruiter, panel)
  async with request.form(max_files=0, max_fields=len(DEBRIEF_FIELDS)) as form:
    try:
      decision = Decision(_field(form, "decision"))
      reason = Reason(_field(form, "reason"))
      supersedes_text = _field(form, "supersedes")
      supersedes = DebriefId(supersedes_text) if supersedes_text else None
    except ValueError:
      error = "Pick Hire or No-hire and write a reason of up to 1000 characters."
      return await run_in_threadpool(
        _render_panel,
        request,
        scorecards,
        recruiter,
        view,
        error=error,
        code=status.HTTP_422_UNPROCESSABLE_CONTENT,
      )
  recorded = await run_in_threadpool(
    scorecards.panels.record_debrief,
    recruiter.scope,
    recruiter.actor,
    view.id,
    decision,
    reason,
    supersedes,
  )
  match recorded:
    case Debrief():
      return _back(view.id)
    case DebriefFailure.not_owner:
      raise HTTPException(status.HTTP_403_FORBIDDEN)
    case DebriefFailure.unavailable:
      raise HTTPException(status.HTTP_404_NOT_FOUND)
    case DebriefFailure.not_revealed:
      raise HTTPException(status.HTTP_409_CONFLICT)
    case DebriefFailure.conflict:
      latest = await run_in_threadpool(_view, scorecards, recruiter, panel)
      if _same_debrief(latest, recruiter, (decision, reason)):
        return _back(view.id)
      error = "Another Debrief was recorded since this page opened. Read it below first."
      return await run_in_threadpool(
        _render_panel,
        request,
        scorecards,
        recruiter,
        latest,
        error=error,
        code=status.HTTP_409_CONFLICT,
      )
