"""Local sign-in and logout pages. Installed only by an explicitly enabled course app."""

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from talentflow.adapters.http.course_security import (
  COURSE_COOKIE,
  CourseBrowser,
  FormPurpose,
  course_session,
)
from talentflow.adapters.http.pages import GUEST_HEADERS, LAYOUTS, PAGE_HEADERS, nav
from talentflow.adapters.identity.course import COURSE_SESSION_TTL

TEMPLATES = Jinja2Templates(directory=LAYOUTS)
SIGN_IN = "/sign-in"
SIGN_OUT = "/sign-out"
AUTH_HEADERS = PAGE_HEADERS | {"Cache-Control": "no-store", "Referrer-Policy": "same-origin"}


def configure_course(app: FastAPI, browser: CourseBrowser) -> None:
  app.state.course_browser = browser

  @app.middleware("http")
  async def loopback_only(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
  ) -> Response:
    if not browser.allows(request):
      headers = (
        PAGE_HEADERS | GUEST_HEADERS if request.url.path.startswith("/guest/") else AUTH_HEADERS
      )
      return Response(status_code=status.HTTP_403_FORBIDDEN, headers=headers)
    cookie = request.cookies.get(COURSE_COOKIE)
    if cookie:
      request.state.course_session = browser.sessions.verify(cookie)
    return await call_next(request)

  def form_page(
    request: Request,
    template: str,
    *,
    purpose: FormPurpose,
    binding: str = "",
    code: int = status.HTTP_200_OK,
  ) -> Response:
    nonce = browser.form_nonce(request, purpose=purpose, binding=binding)
    response = TEMPLATES.TemplateResponse(
      request,
      template,
      {"nav": nav(), "csrf": nonce, "credential_failed": code == status.HTTP_401_UNAUTHORIZED},
      status_code=code,
      headers=AUTH_HEADERS,
    )
    browser.set_form_cookie(response, nonce, purpose=purpose)
    return response

  @app.get(SIGN_IN, include_in_schema=False)
  async def sign_in_page(request: Request) -> Response:
    return form_page(request, "course_sign_in.html", purpose="sign_in")

  @app.post(SIGN_IN, include_in_schema=False)
  async def sign_in(request: Request) -> Response:
    browser.require_origin(request, purpose="sign_in")
    async with request.form(max_files=0, max_fields=2, max_part_size=512) as form:
      nonce, credential = form.get("csrf"), form.get("credential")
    browser.require_form(request, nonce if isinstance(nonce, str) else "", purpose="sign_in")
    token = browser.sessions.exchange(credential) if isinstance(credential, str) else None
    if token is None:
      return form_page(
        request, "course_sign_in.html", purpose="sign_in", code=status.HTTP_401_UNAUTHORIZED
      )
    response = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER, headers=AUTH_HEADERS)
    browser.set_cookie(
      response, COURSE_COOKIE, token, max_age=int(COURSE_SESSION_TTL.total_seconds())
    )
    return response

  @app.get(SIGN_OUT, include_in_schema=False)
  async def sign_out_page(request: Request) -> Response:
    session = course_session(request)
    if session is None:
      return RedirectResponse(SIGN_IN, headers=AUTH_HEADERS)
    return form_page(request, "course_sign_out.html", purpose="actor_write", binding=session.sid)

  @app.post(SIGN_OUT, include_in_schema=False)
  async def sign_out(request: Request) -> Response:
    session = course_session(request)
    if session is None:
      return Response(status_code=status.HTTP_401_UNAUTHORIZED, headers=AUTH_HEADERS)
    browser.require_origin(request, purpose="actor_write")
    async with request.form(max_files=0, max_fields=1, max_part_size=512) as form:
      nonce = form.get("csrf")
    browser.require_form(
      request, nonce if isinstance(nonce, str) else "", purpose="actor_write", binding=session.sid
    )
    response = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER, headers=AUTH_HEADERS)
    browser.set_cookie(response, COURSE_COOKIE, "", max_age=0)
    return response
