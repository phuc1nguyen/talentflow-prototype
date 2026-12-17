"""Sign-in for the browser pages: pick a demo account, and the server signs its recruiter or Admin
token into that kind's HttpOnly cookie.

The token is the one `just token` signs for the same actor and scope, so every route verifies it
as it verifies a bearer token. Each kind has its own cookie, so a Recruiter and an Admin can be
signed in at once in two tabs, and signing out clears only the signing-out kind's cookie. Anyone
who can open the page can sign in as any demo account; the prototype accepts that.
"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from talentflow.adapters.http.auth import (
  ADMIN_COOKIE,
  RECRUITER_COOKIE,
  SignedInAdmin,
  SignedInRecruiter,
  require_same_origin,
  set_browser_cookie,
)
from talentflow.adapters.http.pages import AUTH_HEADERS, LAYOUTS, TENANTS
from talentflow.adapters.identity.demo_accounts import (
  ADMIN_ACCOUNTS,
  ADMINS,
  RECRUITER_ACCOUNTS,
  RECRUITERS,
)
from talentflow.adapters.identity.tokens import (
  ADMIN_LIFETIME,
  RECRUITER_LIFETIME,
  SigningKey,
  sign_admin,
  sign_recruiter,
)

router = APIRouter(include_in_schema=False)
TEMPLATES = Jinja2Templates(directory=LAYOUTS)
HOMES = {"recruiter": "/", "admin": "/admin/"}


def _redirect(path: str) -> RedirectResponse:
  return RedirectResponse(path, status_code=status.HTTP_303_SEE_OTHER, headers=AUTH_HEADERS)


@router.get("/sign-in")
def sign_in_page(
  request: Request,
  recruiter: SignedInRecruiter,
  admin: SignedInAdmin,
  kind: Literal["recruiter", "admin"] | None = None,
) -> Response:
  """`kind` sends a visitor already signed in as that kind back to its app; without it, the
  picker shows, so a signed-in Recruiter can still sign in as an Admin and the reverse."""
  signed_in = {"recruiter": recruiter, "admin": admin}
  if kind is not None and signed_in[kind] is not None:
    return _redirect(HOMES[kind])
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
  recruiter_key: SigningKey | None = request.app.state.recruiter_key
  admin_key: SigningKey | None = request.app.state.admin_key
  if (recruiter_account := RECRUITER_ACCOUNTS.get(actor)) is not None:
    if recruiter_key is None:
      raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE)
    token = sign_recruiter(recruiter_key, recruiter_account.recruiter, lifetime=RECRUITER_LIFETIME)
    cookie, home = RECRUITER_COOKIE, HOMES["recruiter"]
  elif (admin_account := ADMIN_ACCOUNTS.get(actor)) is not None:
    if admin_key is None:
      raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE)
    token = sign_admin(admin_key, admin_account.admin, lifetime=ADMIN_LIFETIME)
    cookie, home = ADMIN_COOKIE, HOMES["admin"]
  else:
    raise HTTPException(status.HTTP_400_BAD_REQUEST)
  response = _redirect(home)
  set_browser_cookie(request, response, cookie, token)
  return response


def _sign_out(request: Request, cookie: str) -> Response:
  require_same_origin(request)
  response = _redirect("/sign-in")
  set_browser_cookie(request, response, cookie, "", max_age=0)
  return response


@router.post("/sign-out")
def sign_out(request: Request) -> Response:
  return _sign_out(request, RECRUITER_COOKIE)


@router.post("/admin/sign-out")
def admin_sign_out(request: Request) -> Response:
  return _sign_out(request, ADMIN_COOKIE)
