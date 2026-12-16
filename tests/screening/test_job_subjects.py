"""The Candidate and Requisition the Screening pages show, read through Intake under RLS."""

import re
from datetime import UTC, datetime

from intake.test_stage04_http import SI_SHARE, Demo, job_location, upload_cv, upload_fields
from intake.test_stage04_http import demo as demo
from screening.test_review import FIXTURES, HIGH, _poll  # pyright: ignore[reportPrivateUsage]
from sqlalchemy import text
from support import (
  CARBON_BANK,
  OTHER_POD,
  REFERENCE_POD,
  Postgres,
  recruiter,
  seed_requisitions,
)

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening_handoff import (
  HandedOffSubjects,
  hand_off_to_screening,
)
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.intake.model import CandidateName, CvUpload
from talentflow.core.screening.review import JobSubject
from talentflow.core.tenancy import ActorId, ConfidentialityTier, JobId, RequisitionId

PDF = b"%PDF-1.7\nSynthetic job subject probe\n"
CONSENT = datetime(2026, 12, 1, 9, tzinfo=UTC)
REFERENCE = recruiter(REFERENCE_POD, clearance=ConfidentialityTier.restricted)
OTHER = recruiter(OTHER_POD, clearance=ConfidentialityTier.restricted)


def _upload(tier: ConfidentialityTier, middle: str | None = "Thị") -> CvUpload:
  return CvUpload(CandidateName("Trần", middle, "Hoa"), "fixture-subject.pdf", PDF, tier, CONSENT)


def test_subjects_show_only_what_the_scope_may_read(database: Database, postgres: Postgres) -> None:
  seed_requisitions(postgres)
  intake = IntakeStore(database, hand_off_to_screening(MemorySink()))
  subjects = HandedOffSubjects(intake)
  reference_job = intake.submit(
    REFERENCE,
    ActorId("act_2c7hn5q8"),
    RequisitionId("req_2c7hn5q8"),
    "1" * 32,
    _upload(ConfidentialityTier.standard),
  )
  other_job = intake.submit(
    OTHER,
    ActorId("act_9k2mz7r6"),
    RequisitionId("req_9k2mz7r6"),
    "2" * 32,
    _upload(ConfidentialityTier.standard),
  )
  bank = recruiter(tenant=CARBON_BANK, clearance=ConfidentialityTier.exec_band_l9)
  bank_job = intake.submit(
    bank,
    ActorId("act_4d7yr5v2"),
    RequisitionId("req_4d7yr5v2"),
    "3" * 32,
    _upload(ConfidentialityTier.exec_band_l9, None),
  )
  assert isinstance(reference_job, JobId) and isinstance(other_job, JobId)
  assert isinstance(bank_job, JobId)
  every = [reference_job, other_job, bank_job]

  assert subjects.subjects(REFERENCE, every) == {
    reference_job: JobSubject("Trần Thị Hoa", "Silico case systems specialist")
  }
  assert subjects.subjects(OTHER, every) == {
    other_job: JobSubject("Trần Thị Hoa", "Silico operations analyst")
  }
  assert subjects.subjects(bank, every) == {
    bank_job: JobSubject("Trần Hoa", "Carbon Bank reconciliation analyst")
  }
  below_clearance = recruiter(tenant=CARBON_BANK, clearance=ConfidentialityTier.restricted)
  assert subjects.subjects(below_clearance, every) == {}
  assert subjects.subjects(recruiter(), every) == {}

  # Another pod's Exclusivity Lock hides the name but not the pod's own Requisition.
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      text("""
        INSERT INTO exclusivity_locks (tenant_id, candidate_id, client_pod_id)
        SELECT tenant_id, candidate_id, :pod FROM intake_cv_uploads WHERE job_id = :job
      """),
      {"pod": OTHER_POD.value, "job": other_job.value},
    )
  assert subjects.subjects(REFERENCE, every) == {
    reference_job: JobSubject(None, "Silico case systems specialist")
  }
  assert subjects.subjects(OTHER, every)[other_job].candidate_name == "Trần Thị Hoa"


def test_pages_name_the_candidate_and_requisition_with_labels_and_ict_times(
  demo: Demo, database: Database, postgres: Postgres
) -> None:
  browser = demo.browser("SI_RECRUITER")
  fields = upload_fields() | {"operation_key": "4" * 32}
  accepted = upload_cv(
    browser, SI_SHARE, fields, filename=HIGH, content=(FIXTURES / HIGH).read_bytes()
  )
  job_path = job_location(accepted).removesuffix("/status")
  _poll(database, "ten_silico:pod_7p2m:2")

  listed = browser.get("/screening/").text
  assert f'{job_path}">Đắc Vân Lam</a>' in listed
  assert "<td>Silico case systems specialist</td>" in listed
  assert re.search(
    r'<time datetime="(\S+\+00:00)" title="\1">\d{2} [A-Z][a-z]{2} \d{4}, \d{2}:\d{2} ICT</time>',
    listed,
  )

  page = browser.get(job_path).text
  assert "<dt>Requisition</dt><dd>Silico case systems specialist</dd>" in page
  assert '<span class="criterion">SQL for case reconciliation</span>' in page
  assert "Sql" not in page
  # `continuity` has no label in the frozen policy, so it reads as its key.
  assert "<li>Continuity</li>" in page

  # The label shown is the one frozen with the upload, not the Requisition's current one.
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      text("""
        UPDATE intake_requisitions
        SET criteria = jsonb_set(criteria, '{0,label}', '"Relabeled after screening"')
        WHERE id = :requisition
      """),
      {"requisition": SI_SHARE},
    )
  assert browser.get(job_path).text == page

  denied = demo.browser("SI_RECRUITER_OTHER_POD").get("/screening/").text
  assert "Đắc Vân Lam" not in denied and "Silico case systems specialist" not in denied

  # Another pod's Exclusivity Lock hides the stored CV pages and Evidence quotes, not the Band.
  assert 'class="cv-page"' in page and '<blockquote class="quote">' in page
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      text("""
        INSERT INTO exclusivity_locks (tenant_id, candidate_id, client_pod_id)
        SELECT tenant_id, candidate_id, :pod FROM intake_cv_uploads WHERE job_id = :job
      """),
      {"pod": OTHER_POD.value, "job": job_path.rsplit("/", 1)[-1]},
    )
  locked = browser.get(job_path).text
  assert "Exclusivity Lock" in locked
  assert 'class="cv-page"' not in locked and "<mark" not in locked
  assert '<blockquote class="quote">' not in locked
  assert "Strong" in locked
