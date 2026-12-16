"""Server-rendered pages: one object per module and surface, found by walking this package.

A module declares its pages in `adapters/http/<module>/__init__.py` and keeps its templates in
`<module>/templates/`. `create_app()` mounts every router `discover()` finds, and the recruiter
navigation lists every module that declares `RecruiterPages` with `in_nav` left on, so no list names
the modules.
`GuestPages` serves the Guest Review Link from a separate environment that never sees `nav`.
Every recruiter page renders in one frame, `layouts/recruiter.html`, themed by the signed-in
Recruiter's Tenant.
"""

import importlib
import pkgutil
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType
from typing import Any
from zoneinfo import ZoneInfo

import jinja2
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from talentflow.adapters.identity.demo_accounts import NAMES
from talentflow.core.identity import Recruiter
from talentflow.core.tenancy import TenantId

HERE = Path(__file__).parent
LAYOUTS = HERE / "layouts"
STATIC = HERE / "static"

PAGE_HEADERS = {
  "Content-Security-Policy": (
    "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
  )
}
# A guest URL carries the link's token: keep it out of Referer headers and shared caches.
GUEST_HEADERS = {"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}
# A recruiter page shows one Recruiter's Tenant data: keep it out of shared caches.
AUTH_HEADERS = PAGE_HEADERS | {"Cache-Control": "no-store", "Referrer-Policy": "same-origin"}


@dataclass(frozen=True)
class NavItem:
  label: str
  href: str


@dataclass(frozen=True)
class TenantLook:
  """How the frame shows a Tenant: its name, and the `data-tenant` theme tokens.css styles.

  `theme` None keeps the default theme on `:root`.
  """

  name: str
  theme: str | None


TENANTS = MappingProxyType(
  {
    TenantId("ten_carbon_bank"): TenantLook("Carbon Bank", "carbon_bank"),
    TenantId("ten_silico"): TenantLook("Silico", "silico"),
  }
)


def frame(request: Request) -> dict[str, Any]:
  """What `recruiter.html` shows around a page: the navigation and, once a handler's
  `RecruiterAuth` or `SignedInRecruiter` recorded one on `request.state`, the Recruiter and the
  demo account's name, which is None for an actor outside the catalog."""
  recruiter: Recruiter | None = getattr(request.state, "recruiter", None)
  tenant = name = None
  if recruiter is not None:
    tenant = TENANTS.get(recruiter.scope.tenant, TenantLook(recruiter.scope.tenant.value, None))
    name = NAMES.get(recruiter.actor)
  return {
    "nav": nav(),
    "recruiter": recruiter,
    "tenant": tenant,
    "account_name": name,
    "signed_in": recruiter is not None,
  }


ICT = ZoneInfo("Asia/Ho_Chi_Minh")


def ict(moment: datetime) -> str:
  """How a page shows a time: Vietnam's clock, where both Tenants' Recruiters work."""
  return moment.astimezone(ICT).strftime("%d %b %Y, %H:%M ICT")


def utc_iso(moment: datetime) -> str:
  return moment.astimezone(UTC).isoformat()


def _environment(page_dir: Path) -> jinja2.Environment:
  """Layouts load first, so a module's template cannot shadow `recruiter.html`. Every page shows a
  time with the `when` macro in `layouts/_time.html`, built on the `ict` and `utc_iso` filters."""
  environment = jinja2.Environment(
    loader=jinja2.ChoiceLoader(
      [jinja2.FileSystemLoader(LAYOUTS), jinja2.FileSystemLoader(page_dir)]
    ),
    autoescape=True,
    undefined=jinja2.StrictUndefined,
  )
  environment.filters.update(ict=ict, utc_iso=utc_iso)
  return environment


class RecruiterPages:
  """A module's recruiter pages: router at `/<module>`, templates in `<module>/templates/`."""

  def __init__(self, package: str, *, label: str, in_nav: bool = True) -> None:
    self.module = package.rsplit(".", 1)[-1]
    self.label = label
    self.in_nav = in_nav
    self.router = APIRouter(prefix=f"/{self.module}", include_in_schema=False)
    self.templates = Jinja2Templates(env=_environment(Path(str(files(package))) / "templates"))

  def render(self, request: Request, template: str, **context: Any) -> HTMLResponse:
    """A handler may override what `frame()` gives the layout, as scorecards does `signed_in`."""
    context = frame(request) | {"section": NavItem(self.label, f"/{self.module}/")} | context
    return self.templates.TemplateResponse(request, template, context, headers=AUTH_HEADERS)


class GuestPages:
  """A module's pages for a Reviewer holding a Guest Review Link: router at `/guest/<module>`,
  templates in `<module>/templates/guest/`.

  `render` passes no `frame()`, so a guest template sees only what its handler passes, and one
  that extends `recruiter.html` fails to render for want of `nav`.
  """

  def __init__(self, package: str) -> None:
    self.module = package.rsplit(".", 1)[-1]
    self.router = APIRouter(prefix=f"/guest/{self.module}", include_in_schema=False)
    self.templates = Jinja2Templates(
      env=_environment(Path(str(files(package))) / "templates" / "guest")
    )

  def render(self, request: Request, template: str, **context: Any) -> HTMLResponse:
    headers = PAGE_HEADERS | GUEST_HEADERS
    return self.templates.TemplateResponse(request, template, context, headers=headers)


type Pages = RecruiterPages | GuestPages


@cache
def discover() -> tuple[Pages, ...]:
  """Every pages object a subpackage of `talentflow.adapters.http` declares, by module name."""
  found: list[Pages] = []
  for info in sorted(pkgutil.iter_modules([str(HERE)]), key=lambda info: info.name):
    if info.ispkg:
      module = importlib.import_module(f"{__package__}.{info.name}")
      found.extend(
        value for value in vars(module).values() if isinstance(value, RecruiterPages | GuestPages)
      )
  return tuple(found)


@cache
def nav() -> tuple[NavItem, ...]:
  """One entry per recruiter module, in module name order; each module's home is `/<module>/`."""
  return tuple(
    NavItem(pages.label, f"/{pages.module}/")
    for pages in discover()
    if isinstance(pages, RecruiterPages) and pages.in_nav
  )
