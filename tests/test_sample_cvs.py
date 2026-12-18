"""Intake's sample CVs, seeded by `just seed-demo`, screened end to end by the installed worker."""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from intake.test_stage04_http import FORM_HEADERS, ORIGIN, job_location
from pydantic import SecretStr
from pypdf import PdfReader
from screening.test_worker import worker_command
from sqlalchemy import text
from support import ROOT, Postgres, TokenKeys, app_settings, recruiter_token, sign_in

from talentflow.__main__ import build_app
from talentflow.adapters.http.intake.samples import SAMPLES, SampleCv
from talentflow.adapters.telemetry.memory import MemorySink

SEED_DEMO = ROOT / "scripts" / "seed_demo.sql"
DEMO = {
  "SI_RECRUITER": ("req_2c7hn5q8", "ten_silico:pod_7p2m:2"),
  "CB_T3": ("req_7w3vk2r9", "ten_carbon_bank::3"),
}
OPERATION_KEY = re.compile(r'name="operation_key" value="([0-9a-f]{32})"')


def seed_demo(postgres: Postgres) -> None:
  with postgres.bypassing_rls() as superuser:
    superuser.exec_driver_sql(SEED_DEMO.read_text(encoding="utf-8"))


@pytest.fixture
def app(postgres: Postgres, token_keys: TokenKeys, tmp_path: Path) -> FastAPI:
  seed_demo(postgres)
  seed_demo(postgres)
  return build_app(app_settings(postgres, token_keys, tmp_path), MemorySink())


@pytest.fixture
def browser(app: FastAPI, token_keys: TokenKeys) -> Iterator[TestClient]:
  with TestClient(app, base_url=ORIGIN) as client:
    sign_in(client, recruiter_token(token_keys, "SI_RECRUITER"))
    yield client


def screen_form(
  browser: TestClient, sample: str, requisition: str, tier: int = 1
) -> dict[str, str]:
  page = browser.get("/intake/")
  assert page.status_code == 200
  match = OPERATION_KEY.search(page.text)
  assert match is not None
  return {
    "operation_key": match[1],
    "requisition": requisition,
    "confidentiality_tier": str(tier),
    "pdpa_consent": "recorded",
    "sample": sample,
  }


def expected_outcome(postgres: Postgres, location: str, sample: SampleCv) -> str:
  job = location.removeprefix("/screening/jobs/").removesuffix("/status")
  with postgres.bypassing_rls() as superuser:
    status, reason, band = superuser.execute(
      text("""
        SELECT job.status, job.triage_reason, evaluation.result->>'band'
        FROM screening_jobs AS job
        LEFT JOIN screening_evaluations AS evaluation ON evaluation.job_id = job.id
        WHERE job.id = :job
      """),
      {"job": job},
    ).one()
  if status == "triage":
    assert reason == sample.triage
    return "triage"
  assert status == "completed"
  return band


def test_the_catalog_describes_its_pdfs() -> None:
  for filename, sample in SAMPLES.items():
    assert filename == sample.filename
    assert len(PdfReader(BytesIO(sample.content()), strict=True).pages) == sample.pages


@pytest.mark.parametrize("alias", DEMO)
def test_each_sample_lands_where_its_row_promises(
  alias: str, app: FastAPI, token_keys: TokenKeys, postgres: Postgres
) -> None:
  requisition, scope = DEMO[alias]
  with TestClient(app, base_url=ORIGIN) as browser:
    sign_in(browser, recruiter_token(token_keys, alias))
    page = browser.get("/intake/").text
    assert f'<option value="{requisition}">Case systems specialist</option>' in page
    for sample in SAMPLES.values():
      assert sample.label in page and f'value="{sample.filename}"' in page

    for sample in SAMPLES.values():
      before = datetime.now(UTC)
      fields = screen_form(browser, sample.filename, requisition)
      location = job_location(browser.post("/intake/samples", headers=FORM_HEADERS, data=fields))
      execution = worker_command(scope, postgres.app_url)
      assert (execution.returncode, execution.stderr) == (0, "")
      assert expected_outcome(postgres, location, sample) == sample.outcome, sample.label
      assert_upload(postgres, location, sample, before)


def assert_upload(postgres: Postgres, location: str, sample: SampleCv, before: datetime) -> None:
  job = location.removeprefix("/screening/jobs/").removesuffix("/status")
  with postgres.bypassing_rls() as superuser:
    filename, family, middle, given, consent = superuser.execute(
      text("""
        SELECT filename, family_name, middle_name, given_name, pdpa_consent_ts
        FROM intake_cv_uploads JOIN intake_candidate_details USING (tenant_id, candidate_id)
        WHERE job_id = :job
      """),
      {"job": job},
    ).one()
  assert (filename, family, middle, given) == (
    sample.filename,
    sample.name.family,
    sample.name.middle,
    sample.name.given,
  )
  assert before <= consent <= datetime.now(UTC) + timedelta(seconds=1)


def test_only_listed_samples_are_served_or_screened(
  browser: TestClient, postgres: Postgres
) -> None:
  for sample in SAMPLES.values():
    served = browser.get(f"/intake/samples/{sample.filename}")
    assert served.status_code == 200
    assert served.content == sample.content()
    assert served.headers["content-type"] == "application/pdf"
    assert served.headers["content-disposition"] == f'attachment; filename="{sample.filename}"'
  for name in (
    "README.md",
    "fixture-s05-live-held-cv.pdf",
    "..%2Fsamples.py",
    "..%2F..%2F..%2F..%2F..%2F..%2Fpyproject.toml",
  ):
    assert browser.get(f"/intake/samples/{name}").status_code == 404, name

  listed = next(iter(SAMPLES))
  for change in (
    {"sample": "../samples.py"},
    {"sample": "README.md"},
    {"pdpa_consent": ""},
    {"confidentiality_tier": "4"},
  ):
    fields = screen_form(browser, listed, "req_2c7hn5q8") | change
    response = browser.post("/intake/samples", headers=FORM_HEADERS, data=fields)
    assert response.status_code == 422, change
  with postgres.bypassing_rls() as superuser:
    assert superuser.execute(text("SELECT count(*) FROM intake_cv_uploads")).scalar_one() == 0


def test_a_browser_sees_acceptance_and_a_tier_conflict_on_the_page(browser: TestClient) -> None:
  html = FORM_HEADERS | {"Accept": "text/html"}
  listed = next(iter(SAMPLES))
  accepted = browser.post(
    "/intake/samples", headers=html, data=screen_form(browser, listed, "req_2c7hn5q8")
  )
  assert accepted.status_code == 202
  assert "CV accepted" in accepted.text

  conflict = browser.post(
    "/intake/samples", headers=html, data=screen_form(browser, listed, "req_2c7hn5q8", tier=2)
  )
  assert conflict.status_code == 409
  assert "already held with another Confidentiality Tier" in conflict.text
  assert "Screen this CV" in conflict.text


def test_pressing_screen_twice_replays_the_first_job(
  browser: TestClient, postgres: Postgres
) -> None:
  listed = next(iter(SAMPLES))
  fields = screen_form(browser, listed, "req_2c7hn5q8")
  first = job_location(browser.post("/intake/samples", headers=FORM_HEADERS, data=fields))
  with postgres.bypassing_rls() as superuser:
    consent = superuser.execute(text("SELECT pdpa_consent_ts FROM intake_cv_uploads")).scalar_one()

  assert job_location(browser.post("/intake/samples", headers=FORM_HEADERS, data=fields)) == first
  with postgres.bypassing_rls() as superuser:
    assert superuser.execute(
      text("SELECT count(*), max(pdpa_consent_ts) FROM intake_cv_uploads")
    ).one() == (1, consent)
    assert superuser.execute(text("SELECT count(*) FROM screening_jobs")).scalar_one() == 1

  changed = fields | {"confidentiality_tier": "2"}
  assert browser.post("/intake/samples", headers=FORM_HEADERS, data=changed).status_code == 409


def test_with_a_real_model_the_page_says_expected_bands_are_the_mocks(
  postgres: Postgres, token_keys: TokenKeys, tmp_path: Path, browser: TestClient
) -> None:
  assert "Expected with the mock" not in browser.get("/intake/").text
  settings = app_settings(postgres, token_keys, tmp_path).model_copy(
    update={"openrouter_api_key": SecretStr("sk-synthetic")}
  )
  with TestClient(build_app(settings, MemorySink()), base_url=ORIGIN) as client:
    sign_in(client, recruiter_token(token_keys, "SI_RECRUITER"))
    page = client.get("/intake/").text

  assert '<th scope="col">Expected with the mock</th>' in page
  assert "Tier 3 is always scored by the in-process mock and its CV is never sent out." in page
