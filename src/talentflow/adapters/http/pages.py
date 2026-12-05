"""Server-rendered pages: one object per module and surface, found by walking this package.

A module declares its pages in `adapters/http/<module>/__init__.py` and keeps its templates in
`<module>/templates/`. `create_app()` mounts every router `discover()` finds, and the recruiter
navigation lists every module that declares `RecruiterPages`, so no list names the modules.
"""

import importlib
import pkgutil
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

import jinja2
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

HERE = Path(__file__).parent
LAYOUTS = HERE / "layouts"
STATIC = HERE / "static"


@dataclass(frozen=True)
class NavItem:
  label: str
  href: str


def _environment(page_dir: Path) -> jinja2.Environment:
  """Layouts load first, so a module's template cannot shadow `recruiter.html`."""
  return jinja2.Environment(
    loader=jinja2.ChoiceLoader(
      [jinja2.FileSystemLoader(LAYOUTS), jinja2.FileSystemLoader(page_dir)]
    ),
    autoescape=True,
    undefined=jinja2.StrictUndefined,
  )


class RecruiterPages:
  """A module's recruiter pages: router at `/<module>`, templates in `<module>/templates/`."""

  def __init__(self, package: str, *, label: str) -> None:
    self.module = package.rsplit(".", 1)[-1]
    self.label = label
    self.router = APIRouter(prefix=f"/{self.module}", include_in_schema=False)
    self.templates = Jinja2Templates(
      env=_environment(Path(str(files(package))) / "templates"),
      context_processors=[lambda _: {"nav": nav()}],
    )

  def render(self, request: Request, template: str, **context: Any) -> HTMLResponse:
    return self.templates.TemplateResponse(request, template, context)


@cache
def discover() -> tuple[RecruiterPages, ...]:
  """Every pages object a subpackage of `talentflow.adapters.http` declares, by module name."""
  found: list[RecruiterPages] = []
  for info in sorted(pkgutil.iter_modules([str(HERE)]), key=lambda info: info.name):
    if info.ispkg:
      module = importlib.import_module(f"{__package__}.{info.name}")
      found.extend(value for value in vars(module).values() if isinstance(value, RecruiterPages))
  return tuple(found)


@cache
def nav() -> tuple[NavItem, ...]:
  """One entry per recruiter module, in module name order; each module's home is `/<module>/`."""
  return tuple(NavItem(pages.label, f"/{pages.module}/") for pages in discover())
