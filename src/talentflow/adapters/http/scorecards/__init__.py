"""Server-rendered pages for the assigned panel and its authorized debrief."""

from collections.abc import Callable
from contextlib import suppress
from typing import Annotated, cast

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from talentflow.adapters.http.auth import RecruiterAuth, SignedInRecruiter
from talentflow.adapters.http.pages import AUTH_HEADERS, RecruiterPages
from talentflow.core.identity import Recruiter
from talentflow.core.scorecards import (
  DEFAULT_PANEL,
  MAX_REASON_LENGTH,
  DebriefDecision,
  PanelId,
  PanelReview,
  ReviewConflict,
  ReviewUnavailable,
  RubricAnswer,
  RubricResponses,
  Scorecards,
)
from talentflow.core.tenancy import ReviewerActorScope

pages = RecruiterPages(__name__, label="Scorecards", in_nav=False)
type PanelActor = Recruiter | ReviewerActorScope


def configure_scorecards(app: FastAPI, store: Scorecards) -> None:
  app.state.scorecards = store


def _store(request: Request) -> Scorecards | None:
  return cast("Scorecards | None", getattr(request.app.state, "scorecards", None))


def _required_store(request: Request) -> Scorecards:
  store = _store(request)
  if store is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS)
  return store


def _panel_path(panel_id: str) -> PanelId:
  try:
    return PanelId(panel_id)
  except ValueError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS) from None


PanelPath = Annotated[PanelId, Depends(_panel_path)]


def panel_reviewer() -> ReviewerActorScope | None:
  """The assigned Reviewer a request speaks for: none until the scorecard grant on the guest
  token (#25) names one."""
  return None


SignedInReviewer = Annotated[ReviewerActorScope | None, Depends(panel_reviewer)]


def panel_actor(recruiter: SignedInRecruiter, reviewer: SignedInReviewer) -> PanelActor:
  actor = recruiter or reviewer
  if actor is None:
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, headers=AUTH_HEADERS)
  return actor


def required_reviewer(reviewer: SignedInReviewer) -> ReviewerActorScope:
  if reviewer is None:
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, headers=AUTH_HEADERS)
  return reviewer


PanelActorAuth = Annotated[PanelActor, Depends(panel_actor)]
PanelReviewerAuth = Annotated[ReviewerActorScope, Depends(required_reviewer)]


def _review(store: Scorecards, actor: PanelActor, panel_id: PanelId) -> PanelReview:
  match actor:
    case Recruiter(scope=scope):
      return store.review(scope, panel_id, recruiter_actor=actor.actor)
    case ReviewerActorScope():
      return store.review(actor, panel_id)


@pages.router.get("/")
def home(
  request: Request, recruiter: SignedInRecruiter, reviewer: SignedInReviewer
) -> HTMLResponse:
  store, actor = _store(request), recruiter or reviewer
  review = None
  if store is not None and actor is not None:
    with suppress(ReviewUnavailable):
      review = _review(store, actor, DEFAULT_PANEL)
  return pages.render(
    request,
    "home.html",
    review=review,
    signed_in=actor is not None,
    reviewer=isinstance(actor, ReviewerActorScope),
  )


def _read_panel(request: Request, actor: PanelActor, panel_id: PanelId) -> PanelReview:
  try:
    return _review(_required_store(request), actor, panel_id)
  except ReviewUnavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS) from None


@pages.router.get("/{panel_id}")
def panel(request: Request, panel_id: PanelPath, actor: PanelActorAuth) -> HTMLResponse:
  review = _read_panel(request, actor, panel_id)
  reviewer = isinstance(actor, ReviewerActorScope)
  own = next((item for item in review.submissions if item.actor == actor.actor), None)
  return pages.render(
    request,
    "panel.html",
    review=review,
    reviewer=reviewer,
    own=own,
    form=reviewer and own is None and review.revealed_at is None,
    max_reason_length=MAX_REASON_LENGTH,
  )


@pages.router.get("/{panel_id}/results")
def results(request: Request, panel_id: PanelPath, actor: PanelActorAuth) -> HTMLResponse:
  review = _read_panel(request, actor, panel_id)
  if review.revealed_at is None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS)
  reviewer = isinstance(actor, ReviewerActorScope)
  return pages.render(
    request,
    "results.html",
    review=review,
    reviewer=reviewer,
    actor=actor.actor,
    form=not reviewer and review.debrief is None,
    decisions=list(DebriefDecision),
    max_reason_length=MAX_REASON_LENGTH,
  )


def _field(form: FormData, name: str) -> str:
  values = form.getlist(name)
  if len(values) != 1 or not isinstance(values[0], str):
    raise ValueError
  return values[0]


async def _form[T](request: Request, fields: int, parse: Callable[[FormData], T]) -> T:
  async with request.form(max_files=0, max_fields=fields, max_part_size=2048) as form:
    return parse(form)


def _answers(form: FormData) -> tuple[int, RubricResponses]:
  revision = _field(form, "rubric_revision")
  if not revision.isascii() or not revision.isdecimal() or len(revision) > 10:
    raise ValueError

  def answer(key: str) -> RubricAnswer:
    rating = _field(form, f"{key}_rating")
    if rating not in ("1", "2", "3", "4", "5"):
      raise ValueError
    return RubricAnswer(int(rating), _field(form, f"{key}_reason"))

  return int(revision), RubricResponses(evidence=answer("evidence"), risk=answer("risk"))


def _debrief_fields(form: FormData) -> tuple[DebriefDecision, str]:
  return DebriefDecision(_field(form, "decision")), _field(form, "reason")


@pages.router.post("/{panel_id}/submit")
async def submit(
  request: Request, panel_id: PanelPath, reviewer: PanelReviewerAuth
) -> RedirectResponse:
  store = _required_store(request)
  try:
    revision, responses = await _form(request, 5, _answers)
    await run_in_threadpool(store.submit, reviewer, panel_id, revision, responses)
  except ReviewUnavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS) from None
  except ReviewConflict:
    raise HTTPException(
      status.HTTP_409_CONFLICT, detail="This scorecard cannot be changed.", headers=AUTH_HEADERS
    ) from None
  except ValueError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      detail="Choose a rating and enter a brief reason for each criterion.",
      headers=AUTH_HEADERS,
    ) from None
  return RedirectResponse(
    f"/scorecards/{panel_id.value}", status_code=status.HTTP_303_SEE_OTHER, headers=AUTH_HEADERS
  )


@pages.router.post("/{panel_id}/debrief")
async def debrief(
  request: Request, panel_id: PanelPath, recruiter: RecruiterAuth
) -> RedirectResponse:
  store = _required_store(request)
  try:
    decision, reason = await _form(request, 2, _debrief_fields)
    await run_in_threadpool(
      store.save_debrief, recruiter.scope, panel_id, recruiter.actor, decision, reason
    )
  except ReviewUnavailable:
    raise HTTPException(status.HTTP_404_NOT_FOUND, headers=AUTH_HEADERS) from None
  except ReviewConflict:
    raise HTTPException(
      status.HTTP_409_CONFLICT, detail="This debrief cannot be changed.", headers=AUTH_HEADERS
    ) from None
  except ValueError:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      detail="Choose a decision and enter a brief reason.",
      headers=AUTH_HEADERS,
    ) from None
  return RedirectResponse(
    f"/scorecards/{panel_id.value}/results",
    status_code=status.HTTP_303_SEE_OTHER,
    headers=AUTH_HEADERS,
  )
