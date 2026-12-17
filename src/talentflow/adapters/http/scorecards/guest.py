"""The scorecard grant's guest page: every request verifies the token, then opens the one
assignment it names, so the grant is checked on the database clock each time."""

from collections.abc import Mapping

from fastapi import HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from talentflow.adapters.http.auth import panel_reviewer
from talentflow.adapters.http.pages import GUEST_HEADERS, GuestPages
from talentflow.adapters.http.scorecards.wiring import scorecards_of
from talentflow.core.scorecards.model import (
  GuestPanel,
  OpenFailure,
  Rating,
  Reason,
  SubmitFailure,
  Submitted,
  ratings_for,
)
from talentflow.core.scorecards.ports import GuestPanels
from talentflow.core.tenancy import AssignmentScope

guest = GuestPages(__name__.rpartition(".")[0])
REFUSED = {
  OpenFailure.expired: status.HTTP_410_GONE,
  OpenFailure.unavailable: status.HTTP_404_NOT_FOUND,
}
RATINGS = ("1", "2", "3", "4", "5")


def _unavailable(request: Request, code: int) -> HTMLResponse:
  response = guest.render(request, "unavailable.html")
  response.status_code = code
  return response


def _closed(request: Request, code: int = status.HTTP_200_OK) -> HTMLResponse:
  response = guest.render(request, "closed.html")
  response.status_code = code
  return response


type Opened = tuple[GuestPanels, AssignmentScope, GuestPanel]


def _open(request: Request, token: str) -> Opened | HTMLResponse:
  # Every refusal renders the same page, so a forged link learns no more than its status.
  try:
    scope = panel_reviewer(request, token).scope
  except HTTPException as refused:
    return _unavailable(request, refused.status_code)
  scorecards = scorecards_of(request)
  if scorecards is None:
    return _unavailable(request, status.HTTP_404_NOT_FOUND)
  opened = scorecards.guests.open(scope)
  if isinstance(opened, OpenFailure):
    return _unavailable(request, REFUSED[opened])
  return scorecards.guests, scope, opened


def _render(
  request: Request,
  opened: GuestPanel,
  *,
  entered: Mapping[str, str] | None = None,
  error: str | None = None,
) -> HTMLResponse:
  if opened.scorecard is None and not opened.can_submit:
    return _closed(request)
  response = guest.render(
    request, "scorecard.html", panel=opened, entered=entered or {}, error=error
  )
  if error is not None:
    response.status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
  return response


@guest.router.get("/{token}", name="guest_scorecard")
def scorecard(request: Request, token: str) -> HTMLResponse:
  opened = _open(request, token)
  if isinstance(opened, HTMLResponse):
    return opened
  return _render(request, opened[2])


def _field(form: FormData, name: str) -> str:
  values = form.getlist(name)
  return values[0] if len(values) == 1 and isinstance(values[0], str) else ""


@guest.router.post("/{token}")
async def submit(request: Request, token: str) -> Response:
  opened = await run_in_threadpool(_open, request, token)
  if isinstance(opened, HTMLResponse):
    return opened
  guests, scope, panel = opened
  criteria = panel.rubric.criteria
  async with request.form(max_files=0, max_fields=2 * len(criteria) + 1) as form:
    entered = {name: value for name, value in form.items() if isinstance(value, str)}
  try:
    revision = _field(form, "rubric_revision")
    if not (revision.isascii() and revision.isdecimal() and len(revision) <= 10):
      raise ValueError
    rated: dict[str, Rating] = {}
    for criterion in criteria:
      value = _field(form, f"rating-{criterion.key}")
      if value not in RATINGS:
        raise ValueError
      rated[criterion.key] = Rating(int(value), Reason(_field(form, f"reason-{criterion.key}")))
    ratings = ratings_for(panel.rubric, rated)
  except ValueError:
    error = "Rate every criterion from 1 to 5 and write a reason for each, up to 1000 characters."
    return _render(request, panel, entered=entered, error=error)

  result = await run_in_threadpool(guests.submit, scope, int(revision), ratings)
  match result:
    case Submitted() | SubmitFailure.conflict:
      # A conflict is a different Scorecard already stored for this assignment; the page shows it.
      return RedirectResponse(request.url, status.HTTP_303_SEE_OTHER, headers=GUEST_HEADERS)
    case SubmitFailure.closed:
      return _closed(request, status.HTTP_409_CONFLICT)
    case SubmitFailure.expired:
      return _unavailable(request, status.HTTP_410_GONE)
    case SubmitFailure.unavailable:
      return _unavailable(request, status.HTTP_404_NOT_FOUND)
