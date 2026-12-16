"""Recruiter sign-in for the browser pages: a recruiter token goes into an HttpOnly cookie.

The sign-in form verifies the token exactly as `RecruiterAuth` does, so a token the form accepts
is one every recruiter route accepts, from the cookie or from `Authorization: Bearer`.
"""

import logging

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from talentflow.adapters.http.auth import (
  RECRUITER_COOKIE,
  require_same_origin,
  set_browser_cookie,
  verifier,
)
from talentflow.adapters.http.pages import AUTH_HEADERS, LAYOUTS, frame
from talentflow.core.identity import Rejection

logger = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)
TEMPLATES = Jinja2Templates(directory=LAYOUTS)
MAX_TOKEN_BYTES = 4096


def _page(request: Request, *, refused: bool = False) -> Response:
  return TEMPLATES.TemplateResponse(
    request,
    "sign_in.html",
    frame(request) | {"section": None, "refused": refused},
    status_code=status.HTTP_401_UNAUTHORIZED if refused else status.HTTP_200_OK,
    headers=AUTH_HEADERS,
  )


@router.get("/sign-in")
def sign_in_page(request: Request) -> Response:
  return _page(request)


@router.post("/sign-in")
async def sign_in(request: Request) -> Response:
  require_same_origin(request)
  async with request.form(max_files=0, max_fields=1, max_part_size=MAX_TOKEN_BYTES) as form:
    values = form.getlist("token")
  token = values[0].strip() if len(values) == 1 and isinstance(values[0], str) else ""
  outcome = verifier(request).recruiter(token)
  if isinstance(outcome, Rejection):
    logger.info("Refused a recruiter token at sign-in: %s", outcome)
    return _page(request, refused=True)
  response = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER, headers=AUTH_HEADERS)
  set_browser_cookie(request, response, RECRUITER_COOKIE, token)
  return response


@router.post("/sign-out")
def sign_out(request: Request) -> Response:
  require_same_origin(request)
  response = RedirectResponse(
    "/sign-in", status_code=status.HTTP_303_SEE_OTHER, headers=AUTH_HEADERS
  )
  set_browser_cookie(request, response, RECRUITER_COOKIE, "", max_age=0)
  return response
