"""Replay the admitted synthetic Stage 04 PDFs through intake and the installed worker."""

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from typing import TypedDict, cast
from unicodedata import normalize

import pytest
from fastapi.testclient import TestClient
from intake.test_stage04_http import (
  CB_SCREEN,
  SI_FINGERPRINT,
  SI_OTHER,
  SI_SHARE,
  Demo,
  job_location,
  upload_cv,
  upload_fields,
)
from intake.test_stage04_http import demo as demo
from pypdf import PdfReader
from screening.test_worker import CLAIM, REQUISITION, ProbeInputs, ProbeQueue, worker_command
from sqlalchemy import text
from support import (
  CARBON_BANK,
  OTHER_POD,
  READER_CVS,
  REFERENCE_POD,
  SAMPLE_CVS,
  Postgres,
  reader_cv_name,
  recruiter,
)

from talentflow.adapters.cli.screening import worker
from talentflow.adapters.inference.screening.mock import MODEL, DeterministicInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.screening_handoff import HandedOffInputs
from talentflow.adapters.postgres.shortlists.seed_input import (
  BILINGUAL_NAME_PARTS,
  BILINGUAL_PAGES,
  OVERLAP_PAGES,
)
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.screening.inference import Criterion, EvaluationPolicy, Reply, Scored, score
from talentflow.core.screening.model import ScoringModel
from talentflow.core.screening.queue import TriageReason
from talentflow.core.screening.worker import ScreeningInput
from talentflow.core.tenancy import ConfidentialityTier, JobId, RecruiterScope, RequisitionId
from talentflow.lib.redaction import CandidateName, Profile, Redacted, redact

FIXTURES = SAMPLE_CVS
NAME = CandidateName(*BILINGUAL_NAME_PARTS)
SQL = "SQL joins for case reconciliation"
QUEUE = "Hàng đợi bất đồng bộ / async job queue"
AUDIT = "Đối soát nhật ký / audit trail reconciliation"
CONTINUITY = "Disaster-recovery rehearsal"
POLICY = EvaluationPolicy(
  "bp02-criteria-v1",
  (
    Criterion("sql", 25, SQL, "SQL for case reconciliation"),
    Criterion("queue", 35, QUEUE, "Async job queues"),
    Criterion("audit", 25, AUDIT, "Audit trail reconciliation"),
    Criterion("continuity", 15, CONTINUITY),
  ),
)
PRIVATE_LITERALS = (
  "Đắc Vân Lam",
  "Dac Van Lam",
  "cv-marker@bp02.invalid",
  "+84 91 000 0000",
  "37 fixture credits",
  "exec_band_L9",
)
REFERENCE = recruiter(REFERENCE_POD, clearance=ConfidentialityTier.restricted)
OTHER = recruiter(OTHER_POD, clearance=ConfidentialityTier.restricted)
PODLESS = recruiter(clearance=ConfidentialityTier.restricted)
BANK_HIGH = recruiter(tenant=CARBON_BANK)
BANK_LOW = recruiter(tenant=CARBON_BANK, clearance=ConfidentialityTier.restricted)


@dataclass(frozen=True)
class Variant:
  label: str
  score: float
  band: str
  pages: tuple[int, ...]
  missing: tuple[str, ...]

  def file_bytes(self) -> bytes:
    return fixture_bytes(self.label)


HIGH = Variant("si-high", 0.85, "strong", (1, 2, 3), ("continuity",))
CHANGED = Variant("si-changed", 0.60, "partial", (1, 4), ("audit", "continuity"))
MID = Variant("si-mid", 0.60, "partial", (1, 2), ("audit", "continuity"))
LOW = Variant("si-low", 0.25, "insufficient", (1,), ("queue", "audit", "continuity"))


def fixture_bytes(label: str) -> bytes:
  return (FIXTURES / f"fixture-s04-{label}-cv.pdf").read_bytes()


def extracted(pdf: bytes) -> tuple[str, ...]:
  return tuple(page.extract_text() for page in PdfReader(BytesIO(pdf), strict=True).pages)


def page_lines(pages: tuple[str, ...]) -> tuple[list[str], ...]:
  return tuple(normalize("NFC", page).splitlines() for page in pages)


def assert_safe(pages: tuple[str, ...]) -> Redacted:
  result = redact(pages, name=NAME, profile=Profile.model)
  assert isinstance(result, Redacted)
  return result


def test_fixtures_round_trip_native_page_text_and_legacy_cap_counterfactual() -> None:
  original = HIGH.file_bytes()
  mutated = CHANGED.file_bytes()
  assert sha256(original).digest() != sha256(mutated).digest()
  high_pages = extracted(original)
  assert page_lines(high_pages) == page_lines(BILINGUAL_PAGES)
  first, second, third, fourth = page_lines(BILINGUAL_PAGES)
  third[third.index(AUDIT)] = "Hồ sơ kiểm thử / synthetic test notes"
  assert page_lines(extracted(MID.file_bytes())) == (first, second, third, fourth)
  low_second = second.copy()
  low_second[low_second.index(QUEUE)] = "Kiểm tra biểu mẫu / reviewed forms."
  assert page_lines(extracted(LOW.file_bytes())) == (first, low_second, third, fourth)
  second.remove(QUEUE)
  fourth.extend(("SKILLS", QUEUE))
  changed_pages = extracted(mutated)
  assert page_lines(changed_pages) == (first, second, third, fourth)
  assert page_lines(extracted(fixture_bytes("model-refused"))) == page_lines(OVERLAP_PAGES)

  for pages, later, capped_score in ((high_pages, AUDIT, 0.60), (changed_pages, QUEUE, 0.25)):
    model_input = "\n".join(assert_safe(pages).pages)
    assert model_input.index(later) > 4096
    found = DeterministicInference().evaluate((model_input[:4096],), POLICY).outcome
    assert isinstance(found, Scored) and score(found.matched, POLICY) == capped_score


@pytest.mark.parametrize("refused", (False, True), ids=("model-safe", "model-refused"))
def test_worker_calls_the_evaluator_only_with_model_safe_pdf_text(refused: bool) -> None:
  seen: list[tuple[str, ...]] = []

  class Observed(DeterministicInference):
    def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
      seen.append(pages)
      assert policy == POLICY
      return super().evaluate(pages, policy)

  pdf = fixture_bytes("model-refused" if refused else "si-high")
  queue = ProbeQueue(job=CLAIM)
  inputs = ProbeInputs(
    ScreeningInput(
      pdf, NAME, POLICY, REQUISITION, ConfidentialityTier.standard, True, ScoringModel.mock
    )
  )
  assert (
    worker.run_worker(
      queue,
      inputs,
      lambda _data: Observed(),
      worker.worker_options(["--scope", "ten_silico:pod_7p2m:2", "--once"]),
      MemorySink(),
    )
    == 0
  )

  if refused:
    assert seen == []
    assert queue.outcomes == [TriageReason.model_input_refused]
  else:
    assert seen == [assert_safe(extracted(pdf)).pages]
    flattened = "\n".join(seen[0])
    assert "[PII_NAME_01]" in flattened and "[PII_EMAIL_01]" in flattened
    assert all(literal not in flattened for literal in PRIVATE_LITERALS)
    assert AUDIT in flattened and QUEUE in flattened


class _Result(TypedDict):
  policy_version: str
  score: float
  band: str
  matched: list[dict[str, str | int]]
  missing: list[str]
  model: str


def _run_worker(postgres: Postgres, scope: str) -> None:
  execution = worker_command(scope, postgres.app_url)
  assert (execution.returncode, execution.stdout, execution.stderr) == (0, "", "")


def _job_id(location: str) -> str:
  return location.removeprefix("/screening/jobs/").removesuffix("/status")


def _result_url(location: str) -> str:
  return f"/screening/jobs/{_job_id(location)}"


def _job_state(browser: TestClient, location: str, state: str, attempt: int) -> None:
  response = browser.get(location)
  assert response.status_code == 200
  assert (response.json()["status"], response.json()["attempt"]) == (state, attempt)


def _result(database: Database, scope: RecruiterScope, location: str) -> _Result | None:
  with database.transaction(scope) as connection:
    row = connection.execute(
      text("SELECT result FROM screening_evaluations WHERE job_id = :job"),
      {"job": _job_id(location)},
    ).scalar_one_or_none()
  return cast("_Result | None", row)


def _assert_evaluation(
  database: Database, scope: RecruiterScope, location: str, pdf: bytes, expected: Variant
) -> None:
  candidate = _result(database, scope, location)
  assert candidate is not None
  assert (candidate["policy_version"], candidate["model"]) == (POLICY.ref, MODEL)
  assert (candidate["score"], candidate["band"]) == (expected.score, expected.band)
  assert tuple(candidate["missing"]) == expected.missing
  model_pages = assert_safe(extracted(pdf)).pages
  expected_matches: list[dict[str, str | int]] = []
  matched = (criterion for criterion in POLICY.criteria if criterion.key not in expected.missing)
  for criterion, page_no in zip(matched, expected.pages, strict=True):
    assert criterion.span in model_pages[page_no - 1]
    expected_matches.append({"criterion": criterion.key, "page": page_no, "quote": criterion.span})
  assert candidate["matched"] == expected_matches


@pytest.mark.parametrize(
  ("variant", "op_key"),
  [(HIGH, "a" * 32), (CHANGED, "b" * 32), (MID, "c" * 32), (LOW, "d" * 32)],
  ids=("original", "later-page-change", "mid", "low"),
)
def test_silico_pdf_upload_and_installed_worker(
  variant: Variant, op_key: str, demo: Demo, database: Database, postgres: Postgres
) -> None:
  # Parametrization gives each variant a fresh equivalent database and identical request metadata.
  browser = demo.browser("SI_RECRUITER")
  fields = upload_fields() | {"operation_key": op_key}
  pdf = variant.file_bytes()
  location = job_location(upload_cv(browser, SI_SHARE, fields, content=pdf))
  assert job_location(upload_cv(browser, SI_SHARE, fields, content=pdf)) == location
  assert upload_cv(browser, SI_FINGERPRINT, fields, content=pdf).status_code == 409
  different = HIGH.file_bytes() if variant != HIGH else CHANGED.file_bytes()
  assert upload_cv(browser, SI_SHARE, fields, content=different).status_code == 409
  _job_state(browser, location, "queued", 0)
  assert _result(database, REFERENCE, location) is None

  with database.transaction(REFERENCE) as connection:
    (row,) = connection.execute(
      text("""
      SELECT content, requester_id, requisition_id, family_name, middle_name, given_name,
             filename, upload.confidentiality_tier, pdpa_consent_ts, policy_version
      FROM intake_cv_uploads AS upload
      JOIN intake_candidate_details AS details USING (tenant_id, candidate_id)
    """)
    ).all()
    assert tuple(row) == (
      pdf,
      "act_2c7hn5q8",
      SI_SHARE,
      NAME.family,
      NAME.middle,
      NAME.given,
      "fixture-s04-si-high-cv.pdf",
      1,
      datetime(2026, 12, 1, 9, tzinfo=UTC),
      POLICY.ref,
    )

  _run_worker(postgres, "ten_silico:pod_8v6n:2")
  _job_state(browser, location, "queued", 0)
  _run_worker(postgres, "ten_silico:pod_7p2m:2")
  _run_worker(postgres, "ten_silico:pod_7p2m:2")
  _job_state(browser, location, "completed", 1)
  _assert_evaluation(database, REFERENCE, location, pdf, variant)
  workbench = browser.get(_result_url(location))
  assert workbench.status_code == 200
  # The record names the Candidate from Intake's name parts; nothing else private leaves the CV.
  name = "Đắc Vân Lam"
  assert workbench.text.count(name) == 1
  assert all(literal not in workbench.text.replace(name, "") for literal in PRIVATE_LITERALS)
  assert SQL in workbench.text
  assert (QUEUE in workbench.text) == ("queue" not in variant.missing)
  assert (AUDIT in workbench.text) == ("audit" not in variant.missing)


@pytest.mark.parametrize(
  ("pdf", "reason"),
  [
    (b"%PDF-1.4\ntruncated", "unreadable_pdf"),
    (fixture_bytes("model-refused"), "model_input_refused"),
    ((READER_CVS / reader_cv_name("hidden-injection")).read_bytes(), "hidden_text"),
  ],
  ids=("unreadable", "model-refused", "hidden-text"),
)
def test_worker_triage_and_missing_consent_have_no_evaluation(
  pdf: bytes, reason: str, demo: Demo, database: Database, postgres: Postgres
) -> None:
  browser = demo.browser("SI_RECRUITER")
  fields = upload_fields()
  without_consent = {key: value for key, value in fields.items() if key != "pdpa_consent_ts"}
  assert upload_cv(browser, SI_SHARE, without_consent, content=HIGH.file_bytes()).status_code == 422
  with database.transaction(REFERENCE) as connection:
    for relation in (
      "intake_cv_uploads",
      "intake_candidates",
      "screening_jobs",
      "screening_evaluations",
    ):
      assert connection.execute(text(f"SELECT count(*) FROM {relation}")).scalar_one() == 0

  location = job_location(upload_cv(browser, SI_SHARE, fields, content=pdf))
  _run_worker(postgres, "ten_silico:pod_7p2m:2")
  _job_state(browser, location, "triage", 1)
  assert browser.get(location).json()["triage_reason"] == reason
  assert "Review the CV manually." in browser.get(location, headers={"Accept": "text/html"}).text
  assert _result(database, REFERENCE, location) is None


def _deny_reads(browser: TestClient, location: str, status: int = 404) -> None:
  for path in (location, _result_url(location)):
    result = browser.get(path)
    assert result.status_code == status
    assert all(literal not in result.text for literal in (*PRIVATE_LITERALS, AUDIT, QUEUE, SQL))


def test_pilot_scope_controls_with_the_non_owner_app_login(
  demo: Demo, database: Database, postgres: Postgres
) -> None:
  silico = demo.browser("SI_RECRUITER")
  other = demo.browser("SI_RECRUITER_OTHER_POD")
  podless = demo.browser("SI_NO_POD")
  high = demo.browser("CB_T3")
  lower = demo.browser("CB_T2")
  high_bytes, mid_bytes = HIGH.file_bytes(), MID.file_bytes()
  si_location = job_location(upload_cv(silico, SI_SHARE, upload_fields(), content=high_bytes))
  other_location = job_location(upload_cv(other, SI_OTHER, upload_fields(), content=mid_bytes))
  tier2 = upload_fields() | {"confidentiality_tier": "2"}
  tier3 = upload_fields() | {"confidentiality_tier": "3"}
  assert (
    upload_cv(
      lower, CB_SCREEN, tier2 | {"confidentiality_tier": "3"}, content=high_bytes
    ).status_code
    == 404
  )
  high_location = job_location(upload_cv(high, CB_SCREEN, tier3, content=high_bytes))
  low_location = job_location(upload_cv(lower, CB_SCREEN, tier2, content=mid_bytes))

  # Fixture-only administrative annotation of the admitted tier-3 upstream upload.
  with postgres.bypassing_rls() as connection:
    stamped = connection.execute(
      text("""
      UPDATE intake_cv_uploads SET clearance_marker = 'exec_band_L9'
      WHERE job_id = :job
      RETURNING candidate_id
    """),
      {"job": _job_id(high_location)},
    ).scalar_one()
  high_job = JobId(_job_id(high_location))
  inputs = HandedOffInputs(database)
  marker = text("SELECT clearance_marker FROM intake_cv_uploads WHERE candidate_id = :candidate")
  with database.transaction(BANK_HIGH) as connection:
    assert connection.execute(marker, {"candidate": stamped}).scalar_one() == "exec_band_L9"
  for blocked_scope in (BANK_LOW, REFERENCE, OTHER, PODLESS):
    with database.transaction(blocked_scope) as connection:
      assert connection.execute(marker, {"candidate": stamped}).all() == []
    assert inputs.load(blocked_scope, high_job) is None
  model_data = inputs.load(BANK_HIGH, high_job)
  assert model_data == ScreeningInput(
    high_bytes,
    NAME,
    POLICY,
    RequisitionId(CB_SCREEN),
    ConfidentialityTier.exec_band_l9,
    True,
    ScoringModel.mock,
  )
  assert "exec_band_L9" not in "\n".join(extracted(high_bytes))

  _run_worker(postgres, "ten_carbon_bank::2")
  _job_state(high, high_location, "queued", 0)
  _job_state(lower, low_location, "completed", 1)
  _assert_evaluation(database, BANK_LOW, low_location, mid_bytes, MID)
  _run_worker(postgres, "ten_carbon_bank::3")
  _job_state(high, high_location, "completed", 1)
  _assert_evaluation(database, BANK_HIGH, high_location, high_bytes, HIGH)
  _run_worker(postgres, "ten_silico:pod_8v6n:2")
  _job_state(silico, si_location, "queued", 0)
  _job_state(other, other_location, "completed", 1)
  _assert_evaluation(database, OTHER, other_location, mid_bytes, MID)
  _run_worker(postgres, "ten_silico:pod_7p2m:2")
  _job_state(silico, si_location, "completed", 1)
  _assert_evaluation(database, REFERENCE, si_location, high_bytes, HIGH)

  for authorized, location in (
    (silico, si_location),
    (other, other_location),
    (high, high_location),
    (lower, low_location),
  ):
    result = authorized.get(_result_url(location))
    assert result.status_code == 200 and SQL in result.text
    assert "exec_band_L9" not in result.text
  for unauthorized in (other, podless, high, lower):
    _deny_reads(unauthorized, si_location)
  _deny_reads(silico, other_location)
  _deny_reads(silico, high_location)
  _deny_reads(lower, high_location)
  assert _result(database, BANK_LOW, high_location) is None
  assert _result(database, OTHER, si_location) is None
  assert _result(database, PODLESS, si_location) is None
  assert _result(database, BANK_HIGH, si_location) is None
