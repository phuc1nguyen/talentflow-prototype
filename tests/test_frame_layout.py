"""The frame's layout rules, measured in Chromium on the running app at the two target viewports.

The app runs on uvicorn against a migrated test database seeded with enough CV jobs that the
Screening list scrolls, and two screened jobs per Tenant: one with the mock's Evaluation and one
whose Evidence quotes run for hundreds of characters.
Each case opens a page as a Silico or a Carbon Bank Recruiter, or that Tenant's Admin for an Admin
page, and scrolls it to the bottom.
"""

import threading
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from typing import Any
from uuid import uuid4

import pytest
import uvicorn
from fastapi.testclient import TestClient
from intake.test_stage04_http import (
  CB_SCREEN,
  FORM_HEADERS,
  ORIGIN,
  SI_SHARE,
  job_location,
  upload_cv,
  upload_fields,
)
from playwright.sync_api import Browser, Page, sync_playwright
from pydantic import SecretStr
from pypdf import PdfWriter
from support import (
  SAMPLE_CVS,
  Cluster,
  TokenKeys,
  app_settings,
  recruiter_token,
  seed_requisitions,
  sign_in,
)

from talentflow.__main__ import build_app
from talentflow.adapters.cli.screening.worker import run_worker, worker_options
from talentflow.adapters.http.auth import ADMIN_COOKIE, RECRUITER_COOKIE
from talentflow.adapters.identity.demo_accounts import ADMINS
from talentflow.adapters.identity.tokens import ADMIN_LIFETIME, sign_admin
from talentflow.adapters.inference.screening.mock import DeterministicInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.screening import PostgresJobQueue
from talentflow.adapters.postgres.screening_handoff import HandedOffInputs
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.screening.inference import (
  LOCAL,
  EvaluationPolicy,
  Evidence,
  Inference,
  Reply,
  Scored,
)

SCREENED_CV = SAMPLE_CVS / "fixture-s04-si-high-cv.pdf"
LONG_QUOTE_CV = SAMPLE_CVS / "fixture-s04-si-low-cv.pdf"
QUEUED_JOBS = 40
VIEWPORTS = [(1366, 768), (1920, 1080)]
FAMILY_NAMES = ["Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Huỳnh", "Phan", "Vũ"]
GIVEN_NAMES = ["An", "Bình", "Châu", "Dũng", "Giang", "Hạnh"]
TENANTS = {
  "SI_RECRUITER": (SI_SHARE, "ten_silico:pod_7p2m:2"),
  "CB_T3": (CB_SCREEN, "ten_carbon_bank::3"),
}

# Runs in the page after load. Measures the frame at the top, scrolls to the bottom, and measures
# again, so a sticky element that slides or a band outside the shell shows up as a difference.
AUDIT = """async () => {
  const root = document.scrollingElement;
  const [rail, bar, shell, main] = ['.rail', '.topbar', '.shell', 'main']
    .map((selector) => document.querySelector(selector));
  const box = (element) => {
    const r = element.getBoundingClientRect();
    return [r.top, r.left, r.width, r.height];
  };
  const top = { rail: box(rail), bar: box(bar) };
  window.scrollTo(0, root.scrollHeight);
  await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
  const focusable = [...main.querySelectorAll(
    'a[href], button, input:not([type=hidden]), select, textarea, summary, [tabindex]'
  )].filter((element) => element.getClientRects().length > 0);
  const last = focusable.at(-1);
  const lastBox = last.getBoundingClientRect();
  const hit = document.elementFromPoint(
    lastBox.left + lastBox.width / 2, lastBox.top + lastBox.height / 2
  );
  const paint = (element) => getComputedStyle(element).backgroundColor;
  return {
    viewport: [innerWidth, innerHeight],
    scrolled: window.scrollY,
    overflow_x: root.scrollWidth - root.clientWidth,
    rail: [top.rail, box(rail)],
    bar: [top.bar, box(bar)],
    document_height: root.scrollHeight,
    shell: [shell.offsetTop, shell.offsetHeight],
    canvas: [paint(document.documentElement), paint(document.body)],
    canvas_heights: [
      document.documentElement.getBoundingClientRect().height,
      document.body.getBoundingClientRect().height,
    ],
    last: [last.outerHTML.slice(0, 80), lastBox.top, lastBox.bottom, last.contains(hit)],
  };
}"""


@dataclass(frozen=True)
class Site:
  url: str
  tokens: dict[str, str]
  admin_tokens: dict[str, str]
  screened: dict[str, str]
  long_quotes: dict[str, str]


class LongQuotes:
  """Cites each criterion with the first 600 characters of a page that has text."""

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
    cited = [number for number, page in enumerate(pages, start=1) if page.strip()]
    evidence = tuple(
      Evidence(criterion.key, number, pages[number - 1][:600])
      for criterion, number in zip(policy.criteria, cited, strict=False)
    )
    return Reply(Scored(evidence, "synthetic-long-quote-model"), LOCAL)


def _screen_one(database: Database, scope: str, inference: Inference) -> None:
  inputs = HandedOffInputs(database)
  options = worker_options(["--scope", scope, "--once"])
  outcome = run_worker(
    PostgresJobQueue(database), inputs, lambda _data: inference, options, MemorySink()
  )
  assert outcome == 0


def _blank_cv(index: int) -> bytes:
  """Intake holds one CV per file hash and Tenant, so each blank CV carries its own title."""
  writer = PdfWriter()
  writer.add_blank_page(width=72, height=72)
  writer.add_metadata({"/Title": f"Synthetic CV {index}"})
  buffer = BytesIO()
  writer.write(buffer)
  return buffer.getvalue()


def _upload(browser: TestClient, requisition: str, index: int, content: bytes) -> str:
  fields = upload_fields() | {
    "operation_key": uuid4().hex,
    "family_name": FAMILY_NAMES[index % len(FAMILY_NAMES)],
    "given_name": GIVEN_NAMES[index // len(FAMILY_NAMES)],
  }
  accepted = upload_cv(browser, requisition, fields, content=content, headers=FORM_HEADERS)
  return job_location(accepted).removesuffix("/status")


@pytest.fixture(scope="module")
def site(
  cluster: Cluster, token_keys: TokenKeys, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Site]:
  postgres = cluster.migrated_database()
  seed_requisitions(postgres)
  # A synthetic key puts the real-model checkbox on the Intake page; nothing here calls the model.
  settings = app_settings(postgres, token_keys, tmp_path_factory.mktemp("keys")).model_copy(
    update={"openrouter_api_key": SecretStr("sk-synthetic")}
  )
  app = build_app(settings, MemorySink())
  database = Database(postgres.app_url)
  tokens = {alias: recruiter_token(token_keys, alias) for alias in TENANTS}
  admin_tokens = {
    alias: sign_admin(token_keys.admin, account.admin, lifetime=ADMIN_LIFETIME)
    for alias, account in zip(TENANTS, ADMINS, strict=True)
  }
  screened: dict[str, str] = {}
  long_quotes: dict[str, str] = {}
  with TestClient(app, base_url=ORIGIN) as browser:
    for alias, (requisition, scope) in TENANTS.items():
      sign_in(browser, tokens[alias])
      screened[alias] = _upload(browser, requisition, 0, SCREENED_CV.read_bytes())
      _screen_one(database, scope, DeterministicInference())
      long_quotes[alias] = _upload(browser, requisition, 1, LONG_QUOTE_CV.read_bytes())
      _screen_one(database, scope, LongQuotes())
      for index in range(2, QUEUED_JOBS + 2):
        _upload(browser, requisition, index, _blank_cv(index))
  database.dispose()

  server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
  thread = threading.Thread(target=server.run, daemon=True)
  thread.start()
  while not server.started:
    assert thread.is_alive(), "uvicorn stopped before it started"
    threading.Event().wait(0.05)
  port = server.servers[0].sockets[0].getsockname()[1]
  yield Site(f"http://127.0.0.1:{port}", tokens, admin_tokens, screened, long_quotes)
  server.should_exit = True
  thread.join(timeout=10)


@pytest.fixture(scope="module")
def chromium() -> Iterator[Browser]:
  with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    yield browser
    browser.close()


def path_of(site: Site, alias: str, page: str) -> str:
  return {
    "screening list": "/screening/",
    "filtered list": "/screening/?state=queued",
    "screening job": site.screened[alias],
    "long quotes": site.long_quotes[alias],
    "intake": "/intake/",
    "scorecards": "/scorecards/",
    "admin tenant": "/admin/tenancy/",
    "admin queue": "/admin/screening/",
  }[page]


def open_page(
  chromium: Browser, site: Site, alias: str, path: str, size: tuple[int, int], *, phone: bool
) -> Page:
  """Opens path signed in as alias's Recruiter, or its Admin for an Admin page."""
  context = chromium.new_context(
    viewport={"width": size[0], "height": size[1]}, is_mobile=phone, has_touch=phone
  )
  cookie = (
    (ADMIN_COOKIE, site.admin_tokens[alias])
    if path.startswith("/admin/")
    else (RECRUITER_COOKIE, site.tokens[alias])
  )
  context.add_cookies([{"name": cookie[0], "value": cookie[1], "url": site.url}])
  page = context.new_page()
  response = page.goto(site.url + path)
  assert response is not None and response.status == 200, path
  return page


def measure(chromium: Browser, site: Site, alias: str, path: str, size: tuple[int, int]) -> Any:
  page = open_page(chromium, site, alias, path, size, phone=False)
  measured = page.evaluate(AUDIT)
  page.context.close()
  return measured


def unmoved(before: list[float], after: list[float]) -> bool:
  """Equal to within a pixel: the scroll range is a whole number of pixels while text heights are
  not, so at full scroll a sticky box may sit a fraction of a pixel up, which no screen shows."""
  return all(abs(a - b) < 1 for a, b in zip(before, after, strict=True))


@pytest.mark.parametrize("size", VIEWPORTS, ids=lambda size: f"{size[0]}x{size[1]}")
@pytest.mark.parametrize("alias", TENANTS)
@pytest.mark.parametrize(
  "page",
  [
    "screening list",
    "filtered list",
    "screening job",
    "long quotes",
    "intake",
    "scorecards",
    "admin tenant",
    "admin queue",
  ],
)
def test_the_frame_keeps_its_layout_rules(
  chromium: Browser, site: Site, alias: str, page: str, size: tuple[int, int]
) -> None:
  path = path_of(site, alias, page)
  measured = measure(chromium, site, alias, path, size)
  height = measured["viewport"][1]

  if page in ("screening list", "filtered list", "long quotes", "admin queue"):
    assert measured["scrolled"] > 0, f"the seeded {page} page must be long enough to scroll"
  assert measured["overflow_x"] <= 0, "the page scrolls sideways"
  rail_top, rail_bottom = measured["rail"]
  assert unmoved(rail_top, rail_bottom), "the rail moved when the page scrolled to the bottom"
  assert (rail_top[0], rail_top[3]) == (0, height), "the rail is not the viewport tall at the top"
  bar_top, bar_bottom = measured["bar"]
  assert unmoved(bar_top, bar_bottom), "the top bar moved when the page scrolled to the bottom"
  assert bar_top[0] == 0, "the top bar is not pinned to the top"
  assert measured["shell"] == [0, measured["document_height"]], "space sits outside the frame"
  html, body = measured["canvas"]
  assert html == body != "rgba(0, 0, 0, 0)", "html and body must both paint the canvas"
  assert min(measured["canvas_heights"]) >= height, "html or body is shorter than the viewport"
  element, last_top, last_bottom, on_top = measured["last"]
  assert bar_top[3] <= last_top and last_bottom <= height, f"{element} is cut off at full scroll"
  assert on_top, f"{element} is covered at full scroll"


PHONES = [(390, 844), (360, 740)]
PHONE_PAGES = [
  "screening list",
  "screening job",
  "long quotes",
  "intake",
  "scorecards",
  "admin queue",
]

# Runs in the page on a phone. Reports sideways scroll of the page and of each box but the table
# scrollers, which may scroll on their own, and where the rail and the top bar sit.
PHONE_AUDIT = """() => {
  const root = document.scrollingElement;
  const wide = [...document.querySelectorAll('.workspace *')]
    .filter((element) => !element.closest('.table-scroll, pre, code'))
    .filter((element) => element.getBoundingClientRect().right > innerWidth + 1)
    .map((element) => element.outerHTML.slice(0, 80));
  const rail = document.querySelector('.rail').getBoundingClientRect();
  const bar = document.querySelector('.topbar').getBoundingClientRect();
  return {
    overflow_x: root.scrollWidth - root.clientWidth,
    wide,
    rail_right: rail.right,
    rail_visible: getComputedStyle(document.querySelector('.rail')).visibility === 'visible',
    bar: [bar.top, bar.height],
  };
}"""


@pytest.mark.parametrize("size", PHONES, ids=lambda size: f"{size[0]}x{size[1]}")
@pytest.mark.parametrize("alias", TENANTS)
@pytest.mark.parametrize("page", PHONE_PAGES)
def test_the_frame_fits_a_phone_and_opens_the_rail_as_a_drawer(
  chromium: Browser, site: Site, alias: str, page: str, size: tuple[int, int]
) -> None:
  tab = open_page(chromium, site, alias, path_of(site, alias, page), size, phone=True)

  closed = tab.evaluate(PHONE_AUDIT)
  assert closed["overflow_x"] <= 0, "the page scrolls sideways"
  assert closed["wide"] == [], f"these stick out past the screen: {closed['wide']}"
  assert closed["rail_right"] <= 0 and not closed["rail_visible"], "the rail shows while closed"
  assert closed["bar"][0] == 0, "the top bar is not at the top"

  toggle = tab.locator(".nav-toggle")
  toggle.click()
  tab.wait_for_timeout(300)
  opened = tab.evaluate(PHONE_AUDIT)
  assert opened["rail_visible"] and opened["rail_right"] > 0, (
    "the menu button did not open the rail"
  )
  assert toggle.get_attribute("aria-expanded") == "true"
  first_link = tab.locator(".rail-nav a").first
  assert first_link.is_visible()
  box = first_link.bounding_box()
  assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= size[0]

  tab.keyboard.press("Escape")
  tab.wait_for_timeout(300)
  assert toggle.get_attribute("aria-expanded") == "false"
  assert not tab.evaluate(PHONE_AUDIT)["rail_visible"], "Escape did not close the rail"
  tab.context.close()


@pytest.mark.parametrize("size", VIEWPORTS, ids=lambda size: f"{size[0]}x{size[1]}")
def test_the_menu_button_is_hidden_on_wide_screens(
  chromium: Browser, site: Site, size: tuple[int, int]
) -> None:
  tab = open_page(chromium, site, "SI_RECRUITER", "/screening/", size, phone=False)
  assert not tab.locator(".nav-toggle").is_visible()
  assert not tab.locator(".rail-scope").is_visible()
  assert tab.locator(".account .scope-chip").is_visible()
  tab.context.close()
