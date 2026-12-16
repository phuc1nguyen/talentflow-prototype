"""Recruiter sign-in for the browser pages: pick a demo account, and the server signs its recruiter
token into an HttpOnly cookie.

The token is the one `just token` signs for the same actor and scope, so every recruiter route
verifies it as it verifies a bearer token. Anyone who can open the page can sign in as any demo
account; the prototype accepts that.
"""

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from talentflow.adapters.http.auth import (
  RECRUITER_COOKIE,
  SignedInRecruiter,
  require_same_origin,
  set_browser_cookie,
)
from talentflow.adapters.http.pages import AUTH_HEADERS, LAYOUTS, TENANTS
from talentflow.adapters.identity.demo_accounts import ADMINS, RECRUITER_ACCOUNTS, RECRUITERS
from talentflow.adapters.identity.tokens import RECRUITER_LIFETIME, SigningKey, sign_recruiter

router = APIRouter(include_in_schema=False)
TEMPLATES = Jinja2Templates(directory=LAYOUTS)


@router.get("/sign-in")
def sign_in_page(request: Request, signed_in: SignedInRecruiter) -> Response:
  if signed_in is not None:
    return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER, headers=AUTH_HEADERS)
  tenants = [
    (look, [account for account in RECRUITERS if account.recruiter.scope.tenant == tenant])
    for tenant, look in TENANTS.items()
  ]
  return TEMPLATES.TemplateResponse(
    request,
    "sign_in.html",
    {"tenants": tenants, "admins": ADMINS, "looks": TENANTS},
    headers=AUTH_HEADERS,
  )


@router.post("/sign-in")
async def sign_in(request: Request) -> Response:
  require_same_origin(request)
  async with request.form(max_files=0, max_fields=1, max_part_size=64) as form:
    values = form.getlist("actor")
  actor = values[0] if len(values) == 1 and isinstance(values[0], str) else ""
  account = RECRUITER_ACCOUNTS.get(actor)
  key: SigningKey | None = request.app.state.recruiter_key
  if account is None:
    raise HTTPException(status.HTTP_400_BAD_REQUEST)
  if key is None:
    raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE)
  token = sign_recruiter(key, account.recruiter, lifetime=RECRUITER_LIFETIME)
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
