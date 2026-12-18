"""The Intake page offers the real model for Sample CVs, within a daily allowance per visitor and in
total, and records the choice on the Screening Job the worker routes by."""

from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from intake.test_stage04_http import FORM_HEADERS, ORIGIN, upload_cv, upload_fields
from pydantic import SecretStr
from sqlalchemy import text
from support import (
  ACTORS,
  Postgres,
  TokenKeys,
  app_settings,
  recruiter_token,
  sign_in,
)
from test_sample_cvs import OPERATION_KEY, seed_demo

from talentflow.__main__ import build_app
from talentflow.adapters.http.intake.samples import SAMPLES
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.screening_handoff import HandedOffInputs
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.screening.model import ScoringModel
from talentflow.core.tenancy import JobId

SILICO_REQUISITION = "req_2c7hn5q8"
CARBON_BANK_REQUISITION = "req_7w3vk2r9"
SAMPLE = next(iter(SAMPLES))
VISITOR = "203.0.113.9"
OTHER_VISITOR = "198.51.100.7"
CHECKBOX = 'name="real_model" value="requested"'


class Visitors:
  def __init__(self, app: FastAPI, keys: TokenKeys, stack: ExitStack) -> None:
    self._app, self._keys, self._stack = app, keys, stack

  def browser(self, address: str = VISITOR, alias: str = "SI_RECRUITER") -> TestClient:
    browser = self._stack.enter_context(
      TestClient(self._app, base_url=ORIGIN, client=(address, 50000))
    )
    sign_in(browser, recruiter_token(self._keys, alias))
    return browser


@pytest.fixture
def stack() -> Iterator[ExitStack]:
  with ExitStack() as stack:
    yield stack


def visitors(
  postgres: Postgres,
  token_keys: TokenKeys,
  tmp_path: Path,
  stack: ExitStack,
  *,
  key: str | None = "sk-synthetic",
  total: int = 100,
) -> Visitors:
  seed_demo(postgres)
  settings = app_settings(postgres, token_keys, tmp_path).model_copy(
    update={
      "openrouter_api_key": SecretStr(key) if key else None,
      "real_model_daily_total": total,
    }
  )
  return Visitors(build_app(settings, MemorySink()), token_keys, stack)


def screen(
  browser: TestClient,
  *,
  real: bool,
  tier: int = 1,
  requisition: str = SILICO_REQUISITION,
  operation_key: str | None = None,
) -> tuple[str, str]:
  """Press Screen on a fresh Intake page; return the job id and the accepted page."""
  page = browser.get("/intake/").text
  match = OPERATION_KEY.search(page)
  assert match is not None
  fields = {
    "operation_key": operation_key or match[1],
    "requisition": requisition,
    "confidentiality_tier": str(tier),
    "pdpa_consent": "recorded",
    "sample": SAMPLE,
  } | ({"real_model": "requested"} if real else {})
  accepted = browser.post(
    "/intake/samples", headers=FORM_HEADERS | {"Accept": "text/html"}, data=fields
  )
  assert accepted.status_code == 202, accepted.text
  job = accepted.headers["location"].removeprefix("/screening/jobs/").removesuffix("/status")
  return job, accepted.text


def scoring_models(postgres: Postgres, job: str) -> tuple[str, str]:
  """The Scoring model on the Screening Job and on Intake's receipt."""
  with postgres.bypassing_rls() as superuser:
    return superuser.execute(
      text("""
        SELECT job.scoring_model, upload.scoring_model
        FROM screening_jobs AS job JOIN intake_cv_uploads AS upload ON upload.job_id = job.id
        WHERE job.id = :job
      """),
      {"job": job},
    ).one()


def runs_left(browser: TestClient) -> str:
  page = browser.get("/intake/").text
  assert CHECKBOX in page
  return page


def test_a_visitor_gets_five_real_runs_a_day_then_the_mock(
  postgres: Postgres, token_keys: TokenKeys, tmp_path: Path, stack: ExitStack, database: Database
) -> None:
  browser = visitors(postgres, token_keys, tmp_path, stack).browser()
  assert "5 of 5 left today" in runs_left(browser)

  unticked, page = screen(browser, real=False)
  assert scoring_models(postgres, unticked) == ("mock", "mock")
  assert "The deterministic mock will score it." in page
  assert "5 of 5 left today" in runs_left(browser)

  for left in (4, 3, 2, 1, 0):
    job, page = screen(browser, real=True)
    assert scoring_models(postgres, job) == ("real", "real")
    assert "The real model will score it." in page
    assert (f"{left} of 5 left today" if left else "none left today") in runs_left(browser)

  sixth, page = screen(browser, real=True)
  assert scoring_models(postgres, sixth) == ("mock", "mock")
  assert "because no real-model runs are left today" in page
  assert f"{CHECKBOX} disabled>" in runs_left(browser)

  loaded = HandedOffInputs(database).load(ACTORS["SI_RECRUITER"].scope, JobId(job))
  assert loaded is not None and loaded.model is ScoringModel.real

  with postgres.bypassing_rls() as superuser:
    stored = superuser.execute(text("SELECT visitor, used FROM intake_model_allowance")).all()
  assert [used for _, used in stored] == [5]
  assert VISITOR not in stored[0].visitor


def test_another_visitor_keeps_their_own_runs(
  postgres: Postgres, token_keys: TokenKeys, tmp_path: Path, stack: ExitStack
) -> None:
  site = visitors(postgres, token_keys, tmp_path, stack)
  first = site.browser()
  for _ in range(5):
    screen(first, real=True)

  other = site.browser(OTHER_VISITOR)
  assert "5 of 5 left today" in runs_left(other)
  job, _ = screen(other, real=True)
  assert scoring_models(postgres, job) == ("real", "real")


def test_the_total_cap_holds_across_visitors(
  postgres: Postgres, token_keys: TokenKeys, tmp_path: Path, stack: ExitStack
) -> None:
  site = visitors(postgres, token_keys, tmp_path, stack, total=2)
  first = site.browser()
  assert "2 of 5 left today" in runs_left(first)
  for _ in range(2):
    screen(first, real=True)

  other = site.browser(OTHER_VISITOR)
  assert "none left today" in runs_left(other)
  job, page = screen(other, real=True)
  assert scoring_models(postgres, job) == ("mock", "mock")
  assert "because no real-model runs are left today" in page


def test_an_exact_retry_takes_no_second_run_and_a_changed_choice_conflicts(
  postgres: Postgres, token_keys: TokenKeys, tmp_path: Path, stack: ExitStack
) -> None:
  browser = visitors(postgres, token_keys, tmp_path, stack).browser()
  key = "0123456789abcdef0123456789abcdef"
  first, _ = screen(browser, real=True, operation_key=key)
  again, page = screen(browser, real=True, operation_key=key)

  assert again == first
  assert "The real model will score it." in page
  assert "4 of 5 left today" in runs_left(browser)
  unticked = browser.post(
    "/intake/samples",
    headers=FORM_HEADERS,
    data={
      "operation_key": key,
      "requisition": SILICO_REQUISITION,
      "confidentiality_tier": "1",
      "pdpa_consent": "recorded",
      "sample": SAMPLE,
    },
  )
  assert unticked.status_code == 409


def test_a_tier_3_cv_stays_on_the_mock_and_takes_no_run(
  postgres: Postgres, token_keys: TokenKeys, tmp_path: Path, stack: ExitStack
) -> None:
  browser = visitors(postgres, token_keys, tmp_path, stack).browser(alias="CB_T3")
  job, page = screen(browser, real=True, tier=3, requisition=CARBON_BANK_REQUISITION)

  assert scoring_models(postgres, job) == ("mock", "mock")
  assert "because a Tier 3 CV is never sent out" in page
  assert "5 of 5 left today" in runs_left(browser)


def test_an_uploaded_cv_is_always_scored_by_the_mock(
  postgres: Postgres, token_keys: TokenKeys, tmp_path: Path, stack: ExitStack
) -> None:
  browser = visitors(postgres, token_keys, tmp_path, stack).browser()

  uploaded = upload_cv(browser, SILICO_REQUISITION, upload_fields())
  assert uploaded.status_code == 202
  assert scoring_models(postgres, uploaded.json()["job_id"]) == ("mock", "mock")
  asked = upload_cv(browser, SILICO_REQUISITION, upload_fields() | {"real_model": "requested"})
  assert asked.status_code == 400
  assert "5 of 5 left today" in runs_left(browser)


def test_without_a_key_there_is_no_checkbox_and_no_real_model(
  postgres: Postgres, token_keys: TokenKeys, tmp_path: Path, stack: ExitStack
) -> None:
  browser = visitors(postgres, token_keys, tmp_path, stack, key=None).browser()
  page = browser.get("/intake/").text
  assert "real_model" not in page and "Expected with the mock" not in page

  job, accepted = screen(browser, real=False)
  assert scoring_models(postgres, job) == ("mock", "mock")
  assert "will score it" not in accepted
  match = OPERATION_KEY.search(page)
  assert match is not None
  asked = browser.post(
    "/intake/samples",
    headers=FORM_HEADERS,
    data={
      "operation_key": match[1],
      "requisition": SILICO_REQUISITION,
      "confidentiality_tier": "1",
      "pdpa_consent": "recorded",
      "sample": SAMPLE,
      "real_model": "requested",
    },
  )
  assert asked.status_code == 422
