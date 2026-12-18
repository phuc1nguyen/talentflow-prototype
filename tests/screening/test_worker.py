"""The Stage 04 PDF adapter, worker commands and scoped runtime wiring."""

import logging
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import UUID

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import text
from support import CARBON_BANK, OTHER_POD, REFERENCE_POD, Postgres, recruiter, seed_requisitions

from talentflow.adapters.cli.screening.worker import run_worker, worker_options
from talentflow.adapters.inference.screening.mock import MODEL, DeterministicInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening import PostgresJobQueue
from talentflow.adapters.postgres.screening_handoff import hand_off_to_screening
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.intake.model import CandidateName, CvUpload
from talentflow.core.screening.inference import (
  LOCAL,
  Criterion,
  Evaluation,
  EvaluationPolicy,
  Evidence,
  Inference,
  InferenceResult,
  Reply,
  Scored,
  Unavailable,
  UnavailableReason,
  Unusable,
  UnusableReason,
  Usage,
)
from talentflow.core.screening.model import Band, ScoringModel
from talentflow.core.screening.queue import ClaimedJob, JobOutcome, JobState, TriageReason
from talentflow.core.screening.worker import ScreeningInput
from talentflow.core.tenancy import (
  ActorId,
  CandidateId,
  ConfidentialityTier,
  JobId,
  RecruiterScope,
  RequisitionId,
)

NAME = CandidateName("Nguyễn", "Văn", "An")
SPAN = "SQL joins for case reconciliation"
POLICY = EvaluationPolicy("synthetic-policy-v1", (Criterion("sql", 1, SPAN),))
REFERENCE_SCOPE = recruiter(REFERENCE_POD, clearance=ConfidentialityTier.restricted)
OTHER_SCOPE = recruiter(OTHER_POD, clearance=ConfidentialityTier.restricted)
BANK_SCOPE = recruiter(tenant=CARBON_BANK)
REQUISITION = RequisitionId("req_2c7hn5q8")
CLAIM = ClaimedJob(
  JobId("job_workerprobe"),
  CandidateId("cand_workerprobe"),
  ActorId("act_2c7hn5q8"),
  REFERENCE_SCOPE,
  UUID(int=1),
  1,
  REFERENCE_POD,
  ConfidentialityTier.standard,
)


def text_layer_pdf(contents: bytes, *, encrypted: bool = False) -> bytes:
  """Build one synthetic PDF with a standard font and one text-layer instruction."""
  writer = PdfWriter()
  page = writer.add_blank_page(width=612, height=792)
  font = DictionaryObject(
    {
      NameObject("/Type"): NameObject("/Font"),
      NameObject("/Subtype"): NameObject("/Type1"),
      NameObject("/BaseFont"): NameObject("/Helvetica"),
      NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
    }
  )
  page[NameObject("/Resources")] = DictionaryObject(
    {
      NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    }
  )
  stream = DecodedStreamObject()
  stream.set_data(b"BT /F1 12 Tf 72 720 Td (" + contents + b") Tj ET")
  page.replace_contents(stream.flate_encode())
  if encrypted:
    writer.encrypt("synthetic-pdf-password")
  output = BytesIO()
  writer.write(output)
  return output.getvalue()


class ProbeQueue:
  def __init__(
    self, *, job: ClaimedJob | None = None, failed_scope: RecruiterScope | None = None
  ) -> None:
    self.job = job
    self.failed_scope = failed_scope
    self.polled: list[RecruiterScope] = []
    self.outcomes: list[JobOutcome] = []

  def claim(self, poll_scope: RecruiterScope) -> ClaimedJob | None:
    self.polled.append(poll_scope)
    if poll_scope == self.failed_scope:
      raise ValueError("synthetic-restricted-input")
    if self.job is not None and poll_scope == self.job.scope:
      return self.job
    return None

  def finish(self, claim: ClaimedJob, outcome: JobOutcome) -> bool:
    assert claim == self.job and claim is not None
    self.outcomes.append(outcome)
    return True


class ProbeInputs:
  def __init__(self, data: ScreeningInput | None = None) -> None:
    self.data = data

  def load(self, scope: RecruiterScope, job: JobId) -> ScreeningInput:
    assert self.data is not None, "The worker must claim an available job before loading its CV."
    assert (scope, job) == (CLAIM.scope, CLAIM.id)
    return self.data


def screen_pdf(
  pdf: bytes, caplog: pytest.LogCaptureFixture, inference: Inference | None = None
) -> JobOutcome:
  caplog.set_level(logging.WARNING, logger="pypdf")
  queue = ProbeQueue(job=CLAIM)
  inputs = ProbeInputs(
    ScreeningInput(
      pdf,
      NAME.for_redaction(),
      POLICY,
      REQUISITION,
      ConfidentialityTier.standard,
      True,
      ScoringModel.mock,
    )
  )
  options = worker_options(["--scope", "ten_silico:pod_7p2m:2", "--once"])
  inference = inference or DeterministicInference()

  assert run_worker(queue, inputs, lambda _data: inference, options, MemorySink()) == 0
  (outcome,) = queue.outcomes
  return outcome


def test_worker_processes_a_readable_pdf_after_model_redaction(
  caplog: pytest.LogCaptureFixture,
) -> None:
  pdf = text_layer_pdf(b"Nguyen Van An - " + SPAN.encode("ascii"))

  assert screen_pdf(pdf, caplog) == Evaluation(
    "synthetic-policy-v1",
    1.0,
    Band.strong,
    (Evidence("sql", 1, SPAN),),
    (),
    MODEL,
    ("[PII_NAME_01] - " + SPAN,),
  )


class FakeInference:
  def __init__(self, result: InferenceResult, usage: Usage = LOCAL) -> None:
    self.result = result
    self.usage = usage

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
    assert pages == ("[PII_NAME_01] - " + SPAN,) and policy == POLICY
    return Reply(self.result, self.usage)


@pytest.mark.parametrize(
  ("result", "outcome"),
  [
    pytest.param(
      Scored((Evidence("sql", 1, "SQL joins"),), "synthetic-model"),
      Evaluation(
        "synthetic-policy-v1",
        1.0,
        Band.strong,
        (Evidence("sql", 1, "SQL joins"),),
        (),
        "synthetic-model",
        ("[PII_NAME_01] - " + SPAN,),
      ),
      id="scored",
    ),
    pytest.param(
      Scored((Evidence("sql", 1, "Nguyen Van An"),), "synthetic-model"),
      TriageReason.model_evidence_not_on_page,
      id="quote-not-in-model-safe-text",
    ),
    pytest.param(Scored((), "synthetic-model"), TriageReason.model_no_evidence, id="nothing-cited"),
    pytest.param(
      Unusable(UnusableReason.malformed), TriageReason.model_output_malformed, id="unusable"
    ),
    pytest.param(
      Unavailable(UnavailableReason.timeout), TriageReason.model_unavailable, id="unavailable"
    ),
  ],
)
def test_worker_finishes_each_inference_outcome(
  result: InferenceResult, outcome: JobOutcome, caplog: pytest.LogCaptureFixture
) -> None:
  pdf = text_layer_pdf(b"Nguyen Van An - " + SPAN.encode("ascii"))

  assert screen_pdf(pdf, caplog, FakeInference(result)) == outcome


@pytest.mark.parametrize(
  ("pdf", "reason"),
  [
    pytest.param(text_layer_pdf(b""), TriageReason.unreadable_pdf, id="blank"),
    pytest.param(b"%PDF-1.4\ntruncated", TriageReason.unreadable_pdf, id="truncated"),
    pytest.param(
      text_layer_pdf(SPAN.encode("ascii"), encrypted=True),
      TriageReason.unreadable_pdf,
      id="encrypted",
    ),
    pytest.param(
      text_layer_pdf(b"Nguyen Van An.nguyen@example.com"),
      TriageReason.model_input_refused,
      id="model-redaction-refused",
    ),
    pytest.param(
      text_layer_pdf(b"invalid\000text"),
      TriageReason.invalid_model_input,
      id="invalid-model-text",
    ),
  ],
)
def test_worker_triages_unusable_pdfs_without_an_evaluation(
  pdf: bytes, reason: TriageReason, caplog: pytest.LogCaptureFixture
) -> None:
  assert screen_pdf(pdf, caplog) is reason


def test_worker_options_require_an_explicit_scope(capsys: pytest.CaptureFixture[str]) -> None:
  with pytest.raises(SystemExit) as error:
    worker_options(["--once"])

  assert error.value.code == 2
  assert "required: --scope" in capsys.readouterr().err


def test_worker_options_deduplicate_polls_and_leave_once_opt_in() -> None:
  scopes = [
    "--scope",
    "ten_silico:pod_8v6n:2",
    "--scope",
    "ten_carbon_bank::3",
    "--scope",
    "ten_silico:pod_8v6n:2",
  ]

  assert worker_options(scopes).scopes == (OTHER_SCOPE, BANK_SCOPE)
  assert not worker_options(scopes).once
  assert worker_options([*scopes, "--once"]).once


@pytest.mark.parametrize("fail_first_scope", [False, True])
def test_worker_once_polls_all_scopes_even_if_one_fails(
  fail_first_scope: bool, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
  caplog.set_level(logging.WARNING, logger="pypdf")
  queue = ProbeQueue(failed_scope=OTHER_SCOPE if fail_first_scope else None)
  options = worker_options(
    [
      "--scope",
      "ten_silico:pod_8v6n:2",
      "--scope",
      "ten_carbon_bank::3",
      "--scope",
      "ten_silico:pod_7p2m:2",
      "--once",
    ]
  )

  result = run_worker(
    queue, ProbeInputs(), lambda _data: DeterministicInference(), options, MemorySink()
  )
  captured = capsys.readouterr()

  assert queue.polled == [OTHER_SCOPE, BANK_SCOPE, REFERENCE_SCOPE]
  assert result == int(fail_first_scope)
  assert captured.out == ""
  if fail_first_scope:
    assert captured.err == "Screening work could not finish. Pending leases can be retried.\n"
  else:
    assert captured.err == ""


def worker_command(
  scope: str, database_url: str | None, telemetry: Path = Path(os.devnull)
) -> subprocess.CompletedProcess[str]:
  executable = shutil.which("talentflow", path=str(Path(sys.executable).parent))
  assert executable is not None
  env = {
    key: value
    for key, value in os.environ.items()
    if key.upper() in {"PATH", "PYTHONPATH", "SYSTEMROOT"}
  }
  env["TELEMETRY_PATH"] = str(telemetry)
  if database_url is not None:
    env["DATABASE_URL"] = database_url
  return subprocess.run(
    [executable, "--worker", "--scope", scope, "--once"],
    check=False,
    capture_output=True,
    text=True,
    env=env,
    timeout=15,
  )


def test_worker_entrypoint_requires_the_database_url() -> None:
  result = worker_command("ten_silico:pod_7p2m:2", None)

  assert result.returncode == 1
  assert result.stdout == ""
  assert result.stderr == "The worker requires DATABASE_URL for the migrated application login\n"


def test_worker_entrypoint_refuses_privileged_database_logins(postgres: Postgres) -> None:
  for url in (postgres.owner_url, postgres.superuser_url):
    result = worker_command("ten_silico:pod_7p2m:2", url)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "The worker requires the migrated application login\n"


def test_worker_entrypoint_excludes_wrong_pod_and_finishes_its_job_once(
  database: Database, postgres: Postgres
) -> None:
  seed_requisitions(postgres)
  queue = PostgresJobQueue(database)
  store = IntakeStore(database, hand_off_to_screening(MemorySink()))
  upload = CvUpload(
    NAME,
    "fixture-worker-cv.pdf",
    text_layer_pdf(SPAN.encode("ascii")),
    ConfidentialityTier.restricted,
    datetime(2026, 12, 1, 9, tzinfo=UTC),
  )
  job = store.submit(
    REFERENCE_SCOPE, ActorId("act_2c7hn5q8"), RequisitionId("req_2c7hn5q8"), "1" * 32, upload
  )
  assert isinstance(job, JobId)
  initial = queue.status(REFERENCE_SCOPE, job)
  assert initial is not None
  assert initial.status is JobState.queued and initial.attempt == 0

  wrong_pod = worker_command("ten_silico:pod_8v6n:2", postgres.app_url)
  assert wrong_pod.returncode == 0 and wrong_pod.stdout == wrong_pod.stderr == ""
  assert queue.status(REFERENCE_SCOPE, job) == initial

  for _ in range(2):
    right_pod = worker_command("ten_silico:pod_7p2m:2", postgres.app_url)
    assert right_pod.returncode == 0 and right_pod.stdout == right_pod.stderr == ""
    status = queue.status(REFERENCE_SCOPE, job)
    assert status is not None
    assert status.status is JobState.completed and status.attempt == 1

  with database.transaction(REFERENCE_SCOPE) as connection:
    result = connection.execute(
      text("SELECT result FROM screening_evaluations WHERE job_id = :job"),
      {"job": job.value},
    ).scalar_one()
  assert result == {
    "policy_version": "bp02-criteria-v1",
    "score": 0.25,
    "band": "insufficient",
    "matched": [{"criterion": "sql", "page": 1, "quote": SPAN}],
    "missing": ["queue", "audit", "continuity"],
    "model": MODEL,
    "pages": [SPAN],
    "labels": {
      "sql": "SQL for case reconciliation",
      "queue": "Async job queues",
      "audit": "Audit trail reconciliation",
    },
  }
