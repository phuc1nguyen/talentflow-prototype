"""Recruiter intake through the HTTP app and Postgres application login."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from pypdf import PdfWriter
from sqlalchemy import text
from support import Postgres, TokenKeys, app_settings, recruiter_token, seed_requisitions, sign_in

from talentflow.__main__ import build_app
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.config import Settings

ORIGIN = "http://127.0.0.1:8095"
FORM_HEADERS = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
SI_SHARE = "req_2c7hn5q8"
SI_OTHER = "req_9k2mz7r6"
SI_FINGERPRINT = "req_3p7mx6d9"
CB_SCREEN = "req_4d7yr5v2"
OPERATION = "0123456789abcdef0123456789abcdef"
CANDIDATE_NAME = "Đắc"
FILENAME = "fixture-s04-si-high-cv.pdf"
CONSENT = "2026-12-01T09:00:00Z"
COUNTS = text("""
  SELECT (SELECT count(*) FROM intake_cv_uploads),
    (SELECT count(*) FROM intake_candidates), (SELECT count(*) FROM screening_jobs),
    (SELECT count(*) FROM screening_evaluations)
""")


@dataclass
class Demo:
  app: FastAPI
  settings: Settings
  keys: TokenKeys
  stack: ExitStack
  events: MemorySink

  def browser(self, alias: str | None = None, *, app: FastAPI | None = None) -> TestClient:
    """A browser on the app, signed in as the Recruiter `alias` names when one does."""
    browser = self.stack.enter_context(TestClient(app or self.app, base_url=ORIGIN))
    if alias is not None:
      sign_in(browser, recruiter_token(self.keys, alias))
    return browser


@pytest.fixture
def demo(postgres: Postgres, token_keys: TokenKeys, tmp_path: Path) -> Iterator[Demo]:
  seed_requisitions(postgres)
  settings = app_settings(postgres, token_keys, tmp_path)
  events = MemorySink()
  with ExitStack() as stack:
    yield Demo(build_app(settings, events), settings, token_keys, stack, events)


def upload_fields() -> dict[str, str]:
  return {
    "operation_key": OPERATION,
    "family_name": CANDIDATE_NAME,
    "middle_name": "Vân",
    "given_name": "Lam",
    "confidentiality_tier": "1",
    "pdpa_consent_ts": CONSENT,
  }


def _pdf(pages: int = 1) -> bytes:
  writer = PdfWriter()
  for _ in range(pages):
    writer.add_blank_page(width=72, height=72)
  buffer = BytesIO()
  writer.write(buffer)
  return buffer.getvalue()


def upload_cv(
  browser: TestClient,
  requisition: str,
  fields: dict[str, str],
  *,
  filename: str = FILENAME,
  content: bytes | None = None,
  headers: dict[str, str] = FORM_HEADERS,
) -> Response:
  return browser.post(
    f"/intake/requisitions/{requisition}/uploads",
    headers=headers,
    data=fields,
    files={"cv": (filename, _pdf() if content is None else content, "application/pdf")},
  )


def job_location(response: Response) -> str:
  assert response.status_code == 202
  assert response.headers["cache-control"] == "no-store"
  assert set(response.json()) == {"job_id", "status_url"}
  expected = f"/screening/jobs/{response.json()['job_id']}/status"
  assert response.headers["location"] == response.json()["status_url"] == expected
  return expected


def _counts(postgres: Postgres) -> tuple[int, ...]:
  with postgres.bypassing_rls() as conn:
    return tuple(conn.execute(COUNTS).one())


def test_upload_persists_queued_result_without_evaluation(demo: Demo, postgres: Postgres) -> None:
  browser = demo.browser("SI_RECRUITER")
  fields = upload_fields()
  assert f'<option value="{SI_SHARE}">' in browser.get("/intake/").text
  assert f'<option value="{SI_OTHER}">' not in browser.get("/intake/").text
  first = upload_cv(browser, SI_SHARE, fields)
  location = job_location(first)
  assert job_location(upload_cv(browser, SI_SHARE, fields)) == location
  state = browser.get(location)
  assert state.status_code == 200
  assert state.headers["cache-control"] == "no-store"
  assert state.json() == {
    "job_id": first.json()["job_id"],
    "status": "queued",
    "attempt": 0,
    "triage_reason": None,
  }
  assert CANDIDATE_NAME not in state.text and FILENAME not in state.text
  assert _counts(postgres) == (1, 1, 1, 0)

  restarted = build_app(demo.settings, MemorySink())
  reconnected = demo.browser("SI_RECRUITER", app=restarted)
  assert reconnected.get(location).json() == state.json()
  assert job_location(upload_cv(reconnected, SI_SHARE, upload_fields())) == location
  assert _counts(postgres) == (1, 1, 1, 0)


def test_changed_authorized_fingerprint_conflicts_without_side_effects(
  demo: Demo, postgres: Postgres
) -> None:
  browser = demo.browser("SI_RECRUITER")
  fields = upload_fields()
  original = job_location(upload_cv(browser, SI_SHARE, fields))
  for changed in (
    upload_cv(browser, SI_FINGERPRINT, fields),
    upload_cv(browser, SI_SHARE, fields, content=_pdf(2)),
    upload_cv(browser, SI_SHARE, fields, filename="renamed.pdf"),
    upload_cv(browser, SI_SHARE, fields | {"family_name": "Nguyễn"}),
    upload_cv(browser, SI_SHARE, fields | {"confidentiality_tier": "2"}),
    upload_cv(browser, SI_SHARE, fields | {"pdpa_consent_ts": "2026-12-01T09:01:00Z"}),
  ):
    assert changed.status_code == 409
    assert "location" not in changed.headers
  assert job_location(upload_cv(browser, SI_SHARE, fields)) == original
  assert _counts(postgres) == (1, 1, 1, 0)


def test_concurrent_retries_share_one_job(demo: Demo, postgres: Postgres) -> None:
  browser = demo.browser("SI_RECRUITER")
  fields = upload_fields()
  with ThreadPoolExecutor(max_workers=2) as pool:
    requests = [pool.submit(upload_cv, browser, SI_SHARE, fields) for _ in range(2)]
    locations = [job_location(request.result()) for request in requests]
  assert locations[0] == locations[1]
  assert _counts(postgres) == (1, 1, 1, 0)


def test_consent_and_pdf_validation_precede_persistence(demo: Demo, postgres: Postgres) -> None:
  browser = demo.browser("SI_RECRUITER")
  fields = upload_fields()
  no_consent = {name: value for name, value in fields.items() if name != "pdpa_consent_ts"}
  assert upload_cv(browser, SI_SHARE, no_consent).status_code == 422
  assert upload_cv(browser, SI_SHARE, fields | {"pdpa_consent_ts": "2026-12-01"}).status_code == 422
  overflow = upload_cv(browser, SI_SHARE, fields | {"pdpa_consent_ts": "0001-01-01T00:00:00+01:00"})
  assert overflow.status_code == 422
  bad_pdf = upload_cv(browser, SI_SHARE, fields, content=b"This is not a PDF.")
  assert bad_pdf.status_code == 422
  assert CANDIDATE_NAME not in bad_pdf.text and FILENAME not in bad_pdf.text
  assert _counts(postgres) == (0, 0, 0, 0)
  assert upload_cv(browser, SI_SHARE, fields).status_code == 202


def test_malformed_and_oversized_multipart_are_rejected(demo: Demo, postgres: Postgres) -> None:
  recruiter = demo.browser("SI_RECRUITER")
  fields = upload_fields()
  url = f"/intake/requisitions/{SI_SHARE}/uploads"
  encoded = recruiter.build_request(
    "POST", url, data=fields, files={"cv": (FILENAME, _pdf(), "application/pdf")}
  )
  media = {"Content-Type": encoded.headers["content-type"]}
  complete = encoded.read()
  truncated = complete.removesuffix(b"--\r\n")
  assert truncated != complete
  malformed = recruiter.post(url, headers=FORM_HEADERS | media, content=truncated)
  assert malformed.status_code == 400
  invalid_boundary = recruiter.post(url, headers=FORM_HEADERS | media, content=b"x" + complete)
  assert invalid_boundary.status_code == 400
  assert invalid_boundary.json() == {"detail": "Malformed CV upload."}

  oversized = recruiter.post(
    url,
    headers=FORM_HEADERS | media,
    content=iter((complete, b"x" * (11 * 1024 * 1024))),
  )
  assert oversized.status_code == 413
  assert _counts(postgres) == (0, 0, 0, 0)


def test_browser_receipt_links_to_job_status(demo: Demo) -> None:
  recruiter = demo.browser("SI_RECRUITER")
  fields = upload_fields()
  accept = {"Accept": "text/html"}
  accepted = upload_cv(recruiter, SI_SHARE, fields, headers=FORM_HEADERS | accept)
  assert accepted.status_code == 202
  assert accepted.headers["cache-control"] == "no-store"
  location = accepted.headers["location"]
  assert f'<a href="{location}">Check job status</a>' in accepted.text
  job = recruiter.get(location, headers=accept)
  assert job.status_code == 200
  assert "<p>Queued</p>" in job.text
  assert job.headers["cache-control"] == "no-store"


def test_the_intake_page_uploads_a_cv_with_a_consent_checkbox(
  demo: Demo, postgres: Postgres
) -> None:
  recruiter = demo.browser("SI_RECRUITER")
  page = recruiter.get("/intake/")
  assert 'action="/intake/uploads" enctype="multipart/form-data"' in page.text
  fields = upload_fields() | {"requisition": SI_SHARE, "pdpa_consent": "recorded"}
  del fields["pdpa_consent_ts"]
  files = {"cv": (FILENAME, _pdf(), "application/pdf")}
  accept = FORM_HEADERS | {"Accept": "text/html"}

  unconsented = {name: value for name, value in fields.items() if name != "pdpa_consent"}
  refused = recruiter.post("/intake/uploads", headers=accept, data=unconsented, files=files)
  assert refused.status_code == 422
  accepted = recruiter.post("/intake/uploads", headers=accept, data=fields, files=files)
  assert accepted.status_code == 202
  assert "Check job status" in accepted.text
  replayed = recruiter.post("/intake/uploads", headers=accept, data=fields, files=files)
  assert replayed.headers["location"] == accepted.headers["location"]
  with postgres.bypassing_rls() as connection:
    stamped = connection.execute(text("SELECT count(*) FROM intake_cv_uploads")).scalar_one()
  assert stamped == 1


def test_recruiter_routes_need_a_token_and_a_same_origin_form(
  demo: Demo, postgres: Postgres
) -> None:
  recruiter = demo.browser("SI_RECRUITER")
  fields = upload_fields()
  anonymous = demo.browser()
  assert upload_cv(anonymous, SI_SHARE, fields).status_code == 401
  assert upload_cv(recruiter, SI_SHARE, fields, headers={}).status_code == 403
  outside = {"Origin": "http://outside.invalid", "Sec-Fetch-Site": "cross-site"}
  assert upload_cv(recruiter, SI_SHARE, fields, headers=outside).status_code == 403
  assert _counts(postgres) == (0, 0, 0, 0)
  location = job_location(upload_cv(recruiter, SI_SHARE, fields))
  assert anonymous.get(location).status_code == 401
  assert recruiter.get(location).status_code == 200


def test_scope_controls_hide_jobs_and_revalidate_retries(demo: Demo, postgres: Postgres) -> None:
  silico = demo.browser("SI_RECRUITER")
  silico_fields = upload_fields()
  silico_job = job_location(upload_cv(silico, SI_SHARE, silico_fields))
  other = demo.browser("SI_RECRUITER_OTHER_POD")
  assert other.get(silico_job).status_code == 404
  assert upload_cv(other, SI_SHARE, upload_fields()).status_code == 404
  other_job = job_location(upload_cv(other, SI_OTHER, upload_fields()))
  assert other.get(other_job).status_code == 200
  assert silico.get(other_job).status_code == 404
  assert upload_cv(silico, SI_OTHER, silico_fields).status_code == 404

  podless = demo.browser("SI_NO_POD")
  assert podless.get(silico_job).status_code == 404
  assert upload_cv(podless, SI_SHARE, silico_fields).status_code == 404

  carbon = demo.browser("CB_T3")
  tier3 = upload_fields() | {"confidentiality_tier": "3"}
  assert carbon.get(silico_job).status_code == 404
  assert upload_cv(carbon, SI_SHARE, tier3).status_code == 404
  tier3_job = job_location(upload_cv(carbon, CB_SCREEN, tier3))
  lower = demo.browser("CB_T2")
  lower_fields = upload_fields()
  assert lower.get(tier3_job).status_code == 404
  assert (
    upload_cv(lower, CB_SCREEN, lower_fields | {"confidentiality_tier": "3"}).status_code == 404
  )
  tier2_job = job_location(
    upload_cv(lower, CB_SCREEN, lower_fields | {"confidentiality_tier": "2"}, content=_pdf(2))
  )
  assert lower.get(tier2_job).status_code == 200
  assert carbon.get(tier2_job).status_code == 200
  assert tier2_job != tier3_job
  assert _counts(postgres) == (4, 3, 4, 0)
