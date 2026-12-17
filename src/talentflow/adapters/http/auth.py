"""Who is asking: the dependencies a page handler declares to get a verified Recruiter, Admin or
Reviewer.

A recruiter or Admin request carries its token in `Authorization: Bearer`, or in its kind's cookie
that the sign-in page sets; both are verified the same way, and each kind's routes refuse the
other kind's token by audience. A guest link carries its token in the URL path,
`/guest/<module>/{token}`. A refused recruiter or Admin token gets 401. A refused guest token gets
410 when it expired and 404 for every other reason, a token for the other guest route included,
so a forged or tampered link learns nothing. Checking the grant row is the module's job, not this
one's. The reason is logged; the token never is.

    @pages.router.get("/candidates")
    def candidates(request: Request, recruiter: RecruiterAuth) -> HTMLResponse: ...

    @guest.router.get("/{token}")
    def review(request: Request, reviewer: ShortlistReviewerAuth) -> HTMLResponse: ...
"""

import logging
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, Response, status

from talentflow.adapters.http.pages import GUEST_HEADERS
from talentflow.core.identity import (
  Admin,
  PanelReviewer,
  Recruiter,
  Rejection,
  Reviewer,
  ShortlistReviewer,
  TokenVerifier,
)

logger = logging.getLogger(__name__)

RECRUITER_COOKIE = "talentflow_recruiter"
ADMIN_COOKIE = "talentflow_admin"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class RefuseAllTokens:
  def recruiter(self, token: str) -> Recruiter | Rejection:
    return Rejection.unknown_key

  def admin(self, token: str) -> Admin | Rejection:
    return Rejection.unknown_key

  def reviewer(self, token: str) -> Reviewer | Rejection:
    return Rejection.unknown_key


def verifier(request: Request) -> TokenVerifier:
  tokens: TokenVerifier = request.app.state.tokens
  return tokens


def require_same_origin(request: Request) -> None:
  """Refuse a state-changing browser request that another origin started.

  SameSite=Strict keeps cookies off cross-site requests; this also refuses a sibling origin on the
  same site.
  """
  if request.method in SAFE_METHODS:
    return
  origins = request.headers.getlist("origin")
  sites = request.headers.getlist("sec-fetch-site")
  own = f"{request.url.scheme}://{request.url.netloc}"
  if origins == [own] and sites in ([], ["same-origin"]):
    return
  raise HTTPException(status.HTTP_403_FORBIDDEN)


def set_browser_cookie(
  request: Request, response: Response, key: str, value: str, *, max_age: int | None = None
) -> None:
  """HttpOnly and SameSite=Strict always; Secure everywhere but a loopback host."""
  response.set_cookie(
    key,
    value,
    max_age=max_age,
    httponly=True,
    samesite="strict",
    secure=request.url.hostname not in LOOPBACK_HOSTS,
  )


def _signed_token(request: Request, authorization: str | None, cookie: str) -> str | Rejection:
  """The bearer token, else the cookie's after the same-origin check."""
  if authorization is not None:
    scheme, _, token = authorization.partition(" ")
    return token if scheme.lower() == "bearer" else Rejection.malformed
  token = request.cookies.get(cookie)
  if not token:
    return Rejection.malformed
  require_same_origin(request)
  return token


def _verify_recruiter(request: Request, authorization: str | None) -> Recruiter | Rejection:
  token = _signed_token(request, authorization, RECRUITER_COOKIE)
  return token if isinstance(token, Rejection) else verifier(request).recruiter(token)


def _verify_admin(request: Request, authorization: str | None) -> Admin | Rejection:
  token = _signed_token(request, authorization, ADMIN_COOKIE)
  return token if isinstance(token, Rejection) else verifier(request).admin(token)


def recruiter(request: Request, authorization: Annotated[str | None, Header()] = None) -> Recruiter:
  outcome = _verify_recruiter(request, authorization)
  match outcome:
    case Recruiter():
      request.state.recruiter = outcome
      return outcome
    case Rejection():
      logger.info("Refused a recruiter token: %s", outcome)
      raise HTTPException(status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"})


def signed_in_recruiter(
  request: Request, authorization: Annotated[str | None, Header()] = None
) -> Recruiter | None:
  """For a page that also renders for a visitor who has not signed in."""
  outcome = _verify_recruiter(request, authorization)
  if isinstance(outcome, Rejection):
    return None
  request.state.recruiter = outcome
  return outcome


def admin(request: Request, authorization: Annotated[str | None, Header()] = None) -> Admin:
  outcome = _verify_admin(request, authorization)
  match outcome:
    case Admin():
      request.state.admin = outcome
      return outcome
    case Rejection():
      logger.info("Refused an Admin token: %s", outcome)
      raise HTTPException(status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"})


def signed_in_admin(
  request: Request, authorization: Annotated[str | None, Header()] = None
) -> Admin | None:
  """For the sign-in page, which renders whether or not an Admin is signed in."""
  outcome = _verify_admin(request, authorization)
  return None if isinstance(outcome, Rejection) else outcome


def _guest[T: (ShortlistReviewer, PanelReviewer)](request: Request, token: str, kind: type[T]) -> T:
  outcome = verifier(request).reviewer(token)
  if isinstance(outcome, kind):
    return outcome
  logger.info(
    "Refused a guest token: %s", outcome if isinstance(outcome, Rejection) else "other_route"
  )
  if outcome is Rejection.expired:
    raise HTTPException(status.HTTP_410_GONE, headers=GUEST_HEADERS)
  raise HTTPException(status.HTTP_404_NOT_FOUND, headers=GUEST_HEADERS)


def shortlist_reviewer(request: Request, token: str) -> ShortlistReviewer:
  """`token` is the guest route's path parameter. A scorecard grant's token is refused here."""
  return _guest(request, token, ShortlistReviewer)


def panel_reviewer(request: Request, token: str) -> PanelReviewer:
  """`token` is the guest route's path parameter. A Guest Review Link's token is refused here."""
  return _guest(request, token, PanelReviewer)


RecruiterAuth = Annotated[Recruiter, Depends(recruiter)]
SignedInRecruiter = Annotated[Recruiter | None, Depends(signed_in_recruiter)]
AdminAuth = Annotated[Admin, Depends(admin)]
SignedInAdmin = Annotated[Admin | None, Depends(signed_in_admin)]
ShortlistReviewerAuth = Annotated[ShortlistReviewer, Depends(shortlist_reviewer)]
PanelReviewerAuth = Annotated[PanelReviewer, Depends(panel_reviewer)]
