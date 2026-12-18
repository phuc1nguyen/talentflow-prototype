"""04 CV Screening emits one PII-free usage event for each outcome it records."""

import json
from enum import StrEnum
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from intake.test_stage04_http import FORM_HEADERS, SI_SHARE, Demo, upload_cv, upload_fields
from intake.test_stage04_http import demo as demo
from pypdf import PdfReader, PdfWriter
from screening.test_pdf_replay import NAME as REFUSED_NAME
from screening.test_pdf_replay import POLICY as REFUSED_POLICY
from screening.test_pdf_replay import fixture_bytes
from screening.test_queue import SCOPE, expire_lease, mock_processor, submit
from screening.test_queue import claim as lease
from screening.test_queue import queued as queued
from screening.test_worker import (
  CLAIM,
  NAME,
  POLICY,
  REQUISITION,
  SPAN,
  FakeInference,
  ProbeInputs,
  ProbeQueue,
  text_layer_pdf,
  worker_command,
)
from sqlalchemy import text
from support import ACTORS, SAMPLE_CVS, Postgres, seed_requisitions

from talentflow.__main__ import build_app
from talentflow.adapters.cli.screening.worker import run_worker, worker_options
from talentflow.adapters.inference.screening.mock import DeterministicInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening import PostgresJobQueue
from talentflow.adapters.postgres.screening_handoff import HandedOffInputs, hand_off_to_screening
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.screening.inference import (
  EvaluationPolicy,
  Evidence,
  Inference,
  ModelProvider,
  Scored,
  Unavailable,
  UnavailableReason,
  Unusable,
  UnusableReason,
  Usage,
)
from talentflow.core.screening.model import Band, ScoringModel
from talentflow.core.screening.queue import ClaimedJob, JobOutcome, TriageReason
from talentflow.core.screening.review import Decision, ReviewFailure
from talentflow.core.screening.worker import ScreeningInput, run_once
from talentflow.core.telemetry import Ref, TelemetryEvent, TenantContext, UiTrigger
from talentflow.core.tenancy import ConfidentialityTier, JobId
from talentflow.lib.redaction import CandidateName

REDACTION_NAME = NAME.for_redaction()
SILICO_POD = TenantContext(Ref("ten_silico"), Ref("pod_7p2m"))
HIGH_CV = SAMPLE_CVS / "fixture-s04-si-high-cv.pdf"
READABLE = text_layer_pdf(b"Nguyen Van An - " + SPAN.encode("ascii"))
CLAIM_REFS = {
  "job": CLAIM.id.ref,
  "candidate": CLAIM.candidate.ref,
  "requisition": REQUISITION.ref,
  "confidentiality_tier": 1,
}


def only(events: MemorySink, name: str) -> TelemetryEvent:
  [event] = [event for event in events.events if event.event_name == name]
  raw = [key for key, value in event.properties.items() if type(value) is str]
  assert raw == [], "A property value is a number, a boolean, a StrEnum or a Ref"
  return event


def worker_events(
  pdf: bytes,
  inference: Inference,
  *,
  name: CandidateName = REDACTION_NAME,
  policy: EvaluationPolicy = POLICY,
  queue: ProbeQueue | None = None,
) -> MemorySink:
  events = MemorySink()
  options = worker_options(["--scope", "ten_silico:pod_7p2m:2", "--once"])
  inputs = ProbeInputs(
    ScreeningInput(
      pdf, name, policy, REQUISITION, ConfidentialityTier.standard, True, ScoringModel.mock
    )
  )
  assert (
    run_worker(queue or ProbeQueue(job=CLAIM), inputs, lambda _data: inference, options, events)
    == 0
  )
  return events


def test_an_upload_reports_its_job_queued_once_and_a_replay_reports_nothing(
  demo: Demo, postgres: Postgres
) -> None:
  browser = demo.browser("SI_RECRUITER")
  fields = upload_fields()
  job = JobId(upload_cv(browser, SI_SHARE, fields).json()["job_id"])
  assert upload_cv(browser, SI_SHARE, fields).json()["job_id"] == job.value
  with postgres.bypassing_rls() as connection:
    candidate = connection.execute(
      text("SELECT candidate_id FROM screening_jobs WHERE id = :id"), {"id": job.value}
    ).scalar_one()

  event = only(demo.events, "screening.job_queued")
  assert len(demo.events.events) == 1
  assert (event.ui_trigger, event.tenant_context) == (UiTrigger("upload_cv"), SILICO_POD)
  assert event.properties == {
    "job": job.ref,
    "candidate": Ref(candidate),
    "requisition": Ref(SI_SHARE),
    "confidentiality_tier": 1,
  }


def test_a_scored_evaluation_reports_its_band_counts_and_latency() -> None:
  event = only(worker_events(READABLE, DeterministicInference()), "screening.evaluation_scored")

  assert (event.ui_trigger, event.tenant_context) == (None, SILICO_POD)
  latency = event.properties["latency_ms"]
  assert isinstance(latency, float) and latency >= 0
  assert event.properties == CLAIM_REFS | {
    "band": Band.strong,
    "score": 1.0,
    "matched_criteria": 1,
    "missing_criteria": 0,
    "page_count": 1,
    "text_page_count": 1,
    "latency_ms": latency,
    "token_cost_usd": 0.0,
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "provider": ModelProvider.local,
  }


@pytest.mark.parametrize(
  ("result", "name", "reason"),
  [
    (
      Unusable(UnusableReason.malformed),
      "screening.evaluation_unusable",
      UnusableReason.malformed,
    ),
    (
      Unavailable(UnavailableReason.timeout),
      "screening.inference_unavailable",
      UnavailableReason.timeout,
    ),
  ],
)
def test_a_model_failure_reports_its_reason_latency_and_cost(
  result: Unusable | Unavailable, name: str, reason: StrEnum
) -> None:
  usage = Usage(0.00125, 900, 300, ModelProvider.fireworks)
  event = only(worker_events(READABLE, FakeInference(result, usage)), name)

  assert (event.ui_trigger, event.tenant_context) == (None, SILICO_POD)
  latency = event.properties["latency_ms"]
  assert isinstance(latency, float) and latency >= 0
  assert event.properties == CLAIM_REFS | {
    "reason": reason,
    "page_count": 1,
    "text_page_count": 1,
    "latency_ms": latency,
    "token_cost_usd": 0.00125,
    "prompt_tokens": 900,
    "completion_tokens": 300,
    "provider": ModelProvider.fireworks,
  }


def test_a_page_without_a_text_layer_counts_toward_pages_but_not_text_pages() -> None:
  writer = PdfWriter(clone_from=PdfReader(BytesIO(READABLE)))
  writer.add_blank_page()
  scanned = BytesIO()
  writer.write(scanned)

  event = only(
    worker_events(scanned.getvalue(), DeterministicInference()), "screening.evaluation_scored"
  )

  assert (event.properties["page_count"], event.properties["text_page_count"]) == (2, 1)


def test_a_quote_off_its_page_reports_the_verified_unusable_reason() -> None:
  scored = Scored((Evidence("sql", 1, "Nguyen Van An"),), "synthetic-model")
  event = only(worker_events(READABLE, FakeInference(scored)), "screening.evaluation_unusable")

  assert event.properties["reason"] is UnusableReason.evidence_not_on_page


@pytest.mark.parametrize(
  ("pdf", "name", "policy", "reason"),
  [
    (b"%PDF-1.7\nno text layer\n", REDACTION_NAME, POLICY, TriageReason.unreadable_pdf),
    (
      fixture_bytes("model-refused"),
      REFUSED_NAME,
      REFUSED_POLICY,
      TriageReason.model_input_refused,
    ),
  ],
  ids=["unreadable-pdf", "model-input-refused"],
)
def test_triage_before_the_model_reports_its_reason(
  pdf: bytes, name: CandidateName, policy: EvaluationPolicy, reason: TriageReason
) -> None:
  events = worker_events(pdf, DeterministicInference(), name=name, policy=policy)

  event = only(events, "screening.job_triaged")
  assert len(events.events) == 1
  assert (event.ui_trigger, event.tenant_context) == (None, SILICO_POD)
  assert event.properties == CLAIM_REFS | {"reason": reason}


def test_an_outcome_the_queue_fenced_off_reports_nothing() -> None:
  class FencedQueue(ProbeQueue):
    def finish(self, claim: ClaimedJob, outcome: JobOutcome) -> bool:
      super().finish(claim, outcome)
      return False

  events = worker_events(READABLE, DeterministicInference(), queue=FencedQueue(job=CLAIM))

  assert list(events.events) == []


def test_exhausted_attempts_report_the_job_triaged(
  queued: tuple[PostgresJobQueue, IntakeStore, JobId], postgres: Postgres, database: Database
) -> None:
  queue, _, job = queued
  for _ in range(3):
    lease(queue)
    expire_lease(postgres, job)
  with postgres.bypassing_rls() as connection:
    candidate = connection.execute(
      text("SELECT candidate_id FROM screening_jobs WHERE id = :id"), {"id": job.value}
    ).scalar_one()
  events = MemorySink()

  assert run_once(queue, HandedOffInputs(database), mock_processor, SCOPE, events)

  event = only(events, "screening.job_triaged")
  assert (event.ui_trigger, event.tenant_context) == (None, SILICO_POD)
  assert event.properties == {
    "job": job.ref,
    "candidate": Ref(candidate),
    "reason": TriageReason.attempts_exhausted,
    "confidentiality_tier": 2,
  }


def test_the_worker_command_appends_events_to_the_telemetry_path(
  database: Database, postgres: Postgres, tmp_path: Path
) -> None:
  seed_requisitions(postgres)
  job = submit(IntakeStore(database, hand_off_to_screening(MemorySink())), 1)
  telemetry = tmp_path / "events" / "telemetry.jsonl"

  execution = worker_command("ten_silico:pod_7p2m:2", postgres.app_url, telemetry)

  assert (execution.returncode, execution.stderr) == (0, "")
  [line] = telemetry.read_text().splitlines()
  event = json.loads(line)
  assert event["event_name"] == "screening.job_triaged"
  assert event["tenant_context"] == {"tenant": "ten_silico", "pod": "pod_7p2m"}
  assert event["properties"]["job"] == job.value
  assert event["properties"]["reason"] == "unreadable_pdf"


def screened(
  demo: Demo, database: Database, app: FastAPI | None = None
) -> tuple[TestClient, JobId]:
  """A Silico Recruiter's upload of a high-band CV, screened by the worker."""
  browser = demo.browser("SI_RECRUITER", app=app)
  accepted = upload_cv(
    browser,
    SI_SHARE,
    upload_fields() | {"operation_key": uuid4().hex},
    filename=HIGH_CV.name,
    content=HIGH_CV.read_bytes(),
  )
  job = JobId(accepted.json()["job_id"])
  inputs = HandedOffInputs(database)
  options = worker_options(["--scope", "ten_silico:pod_7p2m:2", "--once"])
  queue = PostgresJobQueue(database)
  assert (
    run_worker(queue, inputs, lambda _data: DeterministicInference(), options, MemorySink()) == 0
  )
  return browser, job


def review(browser: TestClient, job: JobId, step: str, data: dict[str, str]) -> int:
  return browser.post(
    f"/screening/jobs/{job.value}/{step}",
    headers=FORM_HEADERS,
    data=data,
    follow_redirects=False,
  ).status_code


SHORTLIST = {"expected_revision": "0", "decision": "shortlist", "rationale": "Evidence checked."}
APPROVE = {"expected_revision": "1", "rationale": "Revision verified."}


def test_review_reports_the_disposition_the_approval_and_a_refused_approval(
  demo: Demo, database: Database
) -> None:
  browser, job = screened(demo, database)
  actor = ACTORS["SI_RECRUITER"].actor_id.ref

  assert review(browser, job, "disposition", SHORTLIST) == 303
  event = only(demo.events, "screening.disposition_saved")
  assert (event.ui_trigger, event.tenant_context) == (UiTrigger("save_disposition"), SILICO_POD)
  assert event.properties == {
    "job": job.ref,
    "actor": actor,
    "decision": Decision.shortlist,
    "confidentiality_tier": 1,
  }

  assert review(browser, job, "approve", APPROVE | {"expected_revision": "2"}) == 409
  event = only(demo.events, "screening.approval_refused")
  assert event.ui_trigger == UiTrigger("approve_revision")
  assert event.tenant_context == TenantContext(Ref("ten_silico"))
  assert event.properties == {"job": job.ref, "actor": actor, "reason": ReviewFailure.conflict}

  assert review(browser, job, "approve", APPROVE) == 303
  event = only(demo.events, "screening.revision_approved")
  assert (event.ui_trigger, event.tenant_context) == (UiTrigger("approve_revision"), SILICO_POD)
  assert event.properties == {
    "job": job.ref,
    "source_shortlist": Ref(f"ssl_{job.value.removeprefix('job_')}"),
    "actor": actor,
    "confidentiality_tier": 1,
  }


def test_a_replayed_approval_reports_nothing(demo: Demo, database: Database) -> None:
  browser, job = screened(demo, database)
  assert review(browser, job, "disposition", SHORTLIST) == 303

  assert review(browser, job, "approve", APPROVE) == 303
  assert review(browser, job, "approve", APPROVE) == 303

  only(demo.events, "screening.revision_approved")


def test_a_failing_sink_never_fails_the_approval_it_reports(
  demo: Demo, database: Database, caplog: pytest.LogCaptureFixture
) -> None:
  class FailingSink:
    def emit(self, event: TelemetryEvent) -> None:
      raise RuntimeError("collector down")

  browser, job = screened(demo, database, build_app(demo.settings, FailingSink()))

  assert review(browser, job, "disposition", SHORTLIST) == 303
  assert review(browser, job, "approve", APPROVE) == 303
  assert "Approved revision</dt><dd>1" in browser.get(f"/screening/jobs/{job.value}").text
  dropped = [record for record in caplog.records if record.message == "telemetry event dropped"]
  assert [type(record.exc_info[1]) for record in dropped if record.exc_info] == [RuntimeError] * 3
