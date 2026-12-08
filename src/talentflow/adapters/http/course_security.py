"""Local course browser guards. Course routes use the same origin and form checks."""

import hmac
import ipaddress
import secrets
from time import time
from typing import Literal, cast
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response, status

from talentflow.adapters.identity.course import CourseScope, CourseSession, CourseSessions

COURSE_COOKIE = "talentflow_course"
CSRF_TTL_SECONDS = 300
type FormPurpose = Literal["sign_in", "actor_write", "guest_exchange"]


class CourseBrowser:
  def __init__(self, origin: str, sessions: CourseSessions) -> None:
    parsed = urlsplit(origin)
    if (
      parsed.scheme not in {"http", "https"}
      or parsed.hostname != "127.0.0.1"
      or origin != f"{parsed.scheme}://{parsed.netloc}"
      or parsed.netloc != self._authority(parsed.port, parsed.scheme)
    ):
      raise ValueError("The course browser origin must be an exact 127.0.0.1 origin")
    self.origin = origin
    self.host = parsed.netloc
    self.scheme = parsed.scheme
    self.secure = parsed.scheme == "https"
    self.sessions = sessions
    self._form_key = secrets.token_bytes(32)

  @staticmethod
  def _authority(port: int | None, scheme: str) -> str:
    default_port = 443 if scheme == "https" else 80
    return "127.0.0.1" if port in {None, default_port} else f"127.0.0.1:{port}"

  def allows(self, request: Request) -> bool:
    if (
      request.headers.getlist("host") != [self.host]
      or request.url.scheme != self.scheme
      or request.client is None
    ):
      return False
    try:
      return ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
      return False

  def require_origin(self, request: Request, *, purpose: FormPurpose) -> None:
    origins = request.headers.getlist("origin")
    fetch_sites = request.headers.getlist("sec-fetch-site")
    fetch_is_allowed = fetch_sites in ([], ["same-origin"])
    exact = origins == [self.origin] and fetch_is_allowed
    guest_null = (
      purpose == "guest_exchange" and origins == ["null"] and fetch_sites == ["same-origin"]
    )
    if not exact and not guest_null:
      raise HTTPException(status.HTTP_403_FORBIDDEN)

  def form_nonce(
    self,
    request: Request,
    *,
    purpose: FormPurpose,
    binding: str = "",
  ) -> str:
    previous = request.cookies.get(self._cookie_name(purpose))
    if previous is not None and self._verify_nonce(previous, purpose, binding):
      return previous
    expires = int(time()) + CSRF_TTL_SECONDS
    unsigned = f"{secrets.token_urlsafe(32)}.{expires}"
    return f"{unsigned}.{self._form_signature(unsigned, purpose, binding)}"

  def require_form(
    self,
    request: Request,
    nonce: str,
    *,
    purpose: FormPurpose,
    binding: str = "",
  ) -> None:
    self.require_origin(request, purpose=purpose)
    cookie = request.cookies.get(self._cookie_name(purpose), "")
    if not self._verify_nonce(nonce, purpose, binding) or not hmac.compare_digest(
      nonce.encode(), cookie.encode()
    ):
      raise HTTPException(status.HTTP_403_FORBIDDEN)

  def set_form_cookie(self, response: Response, nonce: str, *, purpose: FormPurpose) -> None:
    self.set_cookie(response, self._cookie_name(purpose), nonce, max_age=CSRF_TTL_SECONDS)

  def set_cookie(self, response: Response, key: str, value: str, *, max_age: int) -> None:
    response.set_cookie(
      key,
      value,
      max_age=max_age,
      httponly=True,
      samesite="strict",
      secure=self.secure,
    )

  @staticmethod
  def _cookie_name(purpose: FormPurpose) -> str:
    return f"talentflow_{purpose}_csrf"

  def _form_signature(self, unsigned: str, purpose: FormPurpose, binding: str) -> str:
    return hmac.digest(self._form_key, f"{purpose}:{binding}:{unsigned}".encode(), "sha256").hex()

  def _verify_nonce(self, value: str, purpose: FormPurpose, binding: str) -> bool:
    nonce, sep, signature = value.rpartition(".")
    random, dot, expiry = nonce.partition(".")
    if not (
      sep
      and dot
      and len(random) == 43
      and len(signature) == 64
      and expiry.isascii()
      and expiry.isdecimal()
      and len(expiry) <= 12
      and value.isascii()
    ):
      return False
    return int(expiry) > time() and hmac.compare_digest(
      signature, self._form_signature(nonce, purpose, binding)
    )


def course_browser(request: Request) -> CourseBrowser:
  browser = getattr(request.app.state, "course_browser", None)
  if not isinstance(browser, CourseBrowser):
    raise HTTPException(status.HTTP_404_NOT_FOUND)
  return browser


def course_session(request: Request) -> CourseSession[CourseScope] | None:
  return cast("CourseSession[CourseScope] | None", getattr(request.state, "course_session", None))
