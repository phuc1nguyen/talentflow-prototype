"""The Guest Review Link: every request verifies its token and checks its grant before reading."""

from fastapi import HTTPException, Request, status
from fastapi.responses import HTMLResponse

from talentflow.adapters.http.auth import shortlist_reviewer
from talentflow.adapters.http.pages import GuestPages
from talentflow.adapters.http.sharing.wiring import sharing_of
from talentflow.core.sharing.workflow import OpenFailure

guest = GuestPages(__name__.rpartition(".")[0])


def _unavailable(request: Request, code: int) -> HTMLResponse:
  response = guest.render(request, "unavailable.html")
  response.status_code = code
  return response


@guest.router.get("/{token}", name="guest_review")
def review(request: Request, token: str) -> HTMLResponse:
  # Every refusal renders the same page, so a forged link learns no more than its status.
  try:
    verified = shortlist_reviewer(request, token)
  except HTTPException as refused:
    return _unavailable(request, refused.status_code)
  sharing = sharing_of(request)
  if sharing is None:
    return _unavailable(request, status.HTTP_404_NOT_FOUND)
  shared = sharing.store.open(verified)
  if shared is OpenFailure.expired:
    return _unavailable(request, status.HTTP_410_GONE)
  if shared is OpenFailure.unavailable:
    return _unavailable(request, status.HTTP_404_NOT_FOUND)
  return guest.render(request, "shortlist.html", candidates=shared)
