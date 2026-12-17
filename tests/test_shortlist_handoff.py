"""The joint handoff removes raw fixture values before constructing a sharing DTO."""

import html
import logging
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from intake.test_stage04_http import (
  FORM_HEADERS,
  SI_SHARE,
  Demo,
  job_location,
  upload_cv,
  upload_fields,
)
from intake.test_stage04_http import demo as demo
from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, ProgrammingError
from support import ACTORS, APP_LOGIN, READER_CVS, Postgres, reader_cv_name

from talentflow.adapters.cli.screening import worker
from talentflow.adapters.cli.screening.worker import run_worker, worker_options
from talentflow.adapters.inference.screening.mock import DeterministicInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.screening import PostgresJobQueue, PostgresScreeningReview
from talentflow.adapters.postgres.screening_handoff import HandedOffInputs
from talentflow.adapters.postgres.shortlists import (
  BoundApprovedShortlists,
  PostgresApprovedShortlists,
  ProjectionWriter,
)
from talentflow.adapters.postgres.shortlists.seed import (
  CARBON_SCOPE,
  OTHER_POD_SCOPE,
  REFERENCE_SCOPE,
  approve_fixture_replacement,
  prep_fixture,
  seed_stage05,
)
from talentflow.adapters.postgres.shortlists.seed_input import BILINGUAL_PAGES, OVERLAP_PAGES
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.screening.review import Decision
from talentflow.core.sharing.projection import ApprovedShortlist
from talentflow.core.tenancy import (
  ConfidentialityTier,
  JobId,
  RecruiterScope,
  ShortlistId,
  ShortlistScope,
  SourceShortlistId,
)
from talentflow.lib.redaction import PiiType, Refused, Residual


def test_fixture_preparation_preserves_ordered_guest_evidence_and_strips_raw_values() -> None:
  assert all(value in "\n".join(BILINGUAL_PAGES) for value in RAW_ONLY)

  approved = prep_fixture("SI_BASE_R1")

  assert isinstance(approved, ApprovedShortlist)
  assert approved.approved_by_actor_id.value == "act_2c7hn5q8"
  assert approved.redaction_profile == "guest"
  assert approved.redaction_version == "bp02-guest-baseline-v1"
  [candidate] = approved.candidates
  assert candidate.label == "Candidate A"
  assert [page.page_number for page in candidate.pages] == [1, 2, 3, 4]
  assert "SQL joins for case reconciliation" in candidate.pages[0].text
  assert "Hàng đợi bất đồng bộ / async job queue" in candidate.pages[1].text
  assert "Đối soát nhật ký / audit trail reconciliation" in candidate.pages[2].text
  assert all(value not in repr(approved) for value in RAW_ONLY)


def test_overlap_refusal_reports_type_and_page_without_any_sharing_projection() -> None:
  assert "Dac Van Lam.lam@bp02.invalid" in OVERLAP_PAGES[0]

  assert prep_fixture("SI_REFUSED") == Refused((Residual(PiiType.email, 1),))


RAW_ONLY = (
  "Đắc Vân Lam",
  "Dac Van Lam",
  "cv-marker@bp02.invalid",
  "+84 91 000 0000",
  "37 fixture credits",
  "Kiteglass Sample Works",
)
REFERENCE = SourceShortlistId("ssl_7f2pk4x8")
CARBON_CONTROL = SourceShortlistId("ssl_5d8mr3h7")
WITHDRAWAL_TRIAL = SourceShortlistId("ssl_9q4pn2s5")


@pytest.fixture
def seeded(database: Database, postgres: Postgres) -> PostgresApprovedShortlists:
  with postgres.bypassing_rls() as connection:
    connection.execute(
      text("""
        INSERT INTO client_pods (id, tenant_id, name)
        VALUES ('pod_7p2m', 'ten_silico', 'Reference Pod'),
               ('pod_8v6n', 'ten_silico', 'Comparison Pod')
        ON CONFLICT DO NOTHING
      """)
    )
  seed_stage05(database)
  return PostgresApprovedShortlists(database)


def test_seeded_picker_contains_only_eligible_revisions_in_each_recruiter_scope(
  seeded: PostgresApprovedShortlists, database: Database
) -> None:
  initial = seeded.list_available(REFERENCE_SCOPE)
  seed_stage05(database)
  assert seeded.list_available(REFERENCE_SCOPE) == initial
  assert {(revision.source_shortlist_id.value, revision.revision) for revision in initial} == {
    ("ssl_7f2pk4x8", 1),
    ("ssl_6b3zr7j2", 1),
    ("ssl_9q4pn2s5", 1),
  }
  assert [
    revision.source_shortlist_id.value for revision in seeded.list_available(OTHER_POD_SCOPE)
  ] == ["ssl_3v6nb2w9"]
  assert seeded.list_available(replace(REFERENCE_SCOPE, pods=frozenset())) == ()
  assert seeded.get(REFERENCE_SCOPE, REFERENCE, 1) == prep_fixture("SI_BASE_R1")
  assert seeded.get(REFERENCE_SCOPE, REFERENCE, 2) is None
  for excluded in ("ssl_8q2vt7m4", "ssl_2t7jc4h9", "ssl_3v6nb2w9", "ssl_5d8mr3h7"):
    assert seeded.get(REFERENCE_SCOPE, SourceShortlistId(excluded), 1) is None

  [carbon] = seeded.list_available(CARBON_SCOPE)
  assert carbon.source_shortlist_id == CARBON_CONTROL
  assert carbon.requisition_id.value == "req_7w3vk2r9"
  assert carbon.approved_by_actor_id.value == "act_5y4js6t8"
  [candidate] = carbon.candidates
  assert candidate.candidate_id.value == "cand_6j8pz5m4"
  assert candidate.pages[-1].text.endswith("Carbon panel access control")
  assert seeded.get(CARBON_SCOPE, REFERENCE, 1) is None
  lower_clearance = replace(CARBON_SCOPE, clearance=ConfidentialityTier.standard)
  assert seeded.get(lower_clearance, CARBON_CONTROL, 1) is None


def test_stored_rows_only_hold_guest_data_and_a_refusal_writes_no_revision(
  seeded: PostgresApprovedShortlists, postgres: Postgres, database: Database
) -> None:
  with database.transaction(REFERENCE_SCOPE) as connection:
    rows = connection.execute(
      text("""
        SELECT source_shortlist_id, revision, row_to_json(r)::text AS record, withdrawn_at
        FROM approved_shortlist_revisions AS r
      """)
    ).all()

  assert {(row.source_shortlist_id, row.revision) for row in rows} == {
    ("ssl_7f2pk4x8", 1),
    ("ssl_6b3zr7j2", 1),
    ("ssl_9q4pn2s5", 1),
    ("ssl_8q2vt7m4", 1),
  }
  for row in rows:
    assert all(value not in row.record for value in RAW_ONLY)
    assert "fixture-s05-si-seeded-cv.pdf" not in row.record
    for upstream_field in ("findings", "filename", "evaluation", "residuals", "raw_pages"):
      assert f'"{upstream_field}"' not in row.record
  assert {row.source_shortlist_id for row in rows if row.withdrawn_at is not None} == {
    "ssl_8q2vt7m4"
  }
  count = text("SELECT count(*) FROM approved_shortlist_revisions")
  with postgres.app_without_scope() as connection:
    assert connection.execute(count).scalar_one() == 0
  guest = ShortlistScope(REFERENCE_SCOPE.tenant, ShortlistId("shl_sample"))
  with database.transaction(guest) as connection:
    assert connection.execute(count).scalar_one() == 0
    assert BoundApprovedShortlists(connection).get_for_release(REFERENCE, 1) is None


def test_replacement_fixture_is_explicit_and_seed_replay_keeps_withdrawal(
  seeded: PostgresApprovedShortlists, database: Database
) -> None:
  first = seeded.get(REFERENCE_SCOPE, REFERENCE, 1)
  assert first is not None
  assert seeded.get(REFERENCE_SCOPE, REFERENCE, 2) is None
  approve_fixture_replacement(database)
  second = seeded.get(REFERENCE_SCOPE, REFERENCE, 2)
  assert second is not None
  assert second.candidates[0].pages[-1].text.endswith("Revision two rehearsal")
  assert seeded.get(REFERENCE_SCOPE, REFERENCE, 1) == first

  with database.transaction(OTHER_POD_SCOPE) as connection:
    assert BoundApprovedShortlists(connection).get_for_release(WITHDRAWAL_TRIAL, 1) is None
    assert not ProjectionWriter(connection).withdraw(
      WITHDRAWAL_TRIAL, 1, withdrawn_at=datetime.now(UTC)
    )
  with database.transaction(REFERENCE_SCOPE) as connection:
    assert BoundApprovedShortlists(connection).get_for_release(WITHDRAWAL_TRIAL, 1) is not None
    assert ProjectionWriter(connection).withdraw(
      WITHDRAWAL_TRIAL, 1, withdrawn_at=datetime.now(UTC)
    )

  seed_stage05(database)
  approve_fixture_replacement(database)
  assert seeded.get(REFERENCE_SCOPE, WITHDRAWAL_TRIAL, 1) is None
  assert seeded.get(REFERENCE_SCOPE, REFERENCE, 2) == second


def test_app_role_cannot_edit_approved_pages_or_insert_above_clearance(
  seeded: PostgresApprovedShortlists, database: Database
) -> None:
  with (
    pytest.raises(ProgrammingError, match="permission denied"),
    database.transaction(REFERENCE_SCOPE) as connection,
  ):
    connection.execute(text("UPDATE approved_shortlist_revisions SET candidates = '[]'"))
  with (
    pytest.raises(ProgrammingError, match="permission denied"),
    database.transaction(REFERENCE_SCOPE) as connection,
  ):
    connection.execute(text("DELETE FROM approved_shortlist_revisions"))

  approved = seeded.get(CARBON_SCOPE, CARBON_CONTROL, 1)
  assert approved is not None
  attempted = replace(approved, revision=2)
  lowest_tier = replace(CARBON_SCOPE, clearance=ConfidentialityTier.standard)
  with (
    pytest.raises(ProgrammingError, match="violates row-level security policy"),
    database.transaction(lowest_tier) as connection,
  ):
    ProjectionWriter(connection).insert(attempted)
  assert seeded.get(CARBON_SCOPE, CARBON_CONTROL, 2) is None


def test_release_lookup_holds_the_revision_until_its_transaction_ends(
  seeded: PostgresApprovedShortlists, database: Database
) -> None:
  withdrew_at = datetime.now(UTC)
  with database.transaction(REFERENCE_SCOPE) as release:
    assert BoundApprovedShortlists(release).get_for_release(WITHDRAWAL_TRIAL, 1) is not None
    with (
      pytest.raises(OperationalError, match="lock timeout"),
      database.transaction(REFERENCE_SCOPE) as competing,
    ):
      competing.execute(text("SET LOCAL lock_timeout = '150ms'"))
      ProjectionWriter(competing).withdraw(WITHDRAWAL_TRIAL, 1, withdrawn_at=withdrew_at)

  with database.transaction(REFERENCE_SCOPE) as retry:
    assert ProjectionWriter(retry).withdraw(WITHDRAWAL_TRIAL, 1, withdrawn_at=withdrew_at)
    assert BoundApprovedShortlists(retry).get_for_release(WITHDRAWAL_TRIAL, 1) is None
  assert seeded.get(REFERENCE_SCOPE, WITHDRAWAL_TRIAL, 1) is None


def test_seed_rejects_an_approval_time_conflict_for_a_fixed_time_fixture(
  seeded: PostgresApprovedShortlists, database: Database
) -> None:
  original = seeded.get(REFERENCE_SCOPE, REFERENCE, 1)
  assert original is not None
  different_time = original.approved_at + timedelta(minutes=1)
  with (
    pytest.raises(ValueError, match="stored fixture revision conflicts"),
    database.transaction(REFERENCE_SCOPE) as connection,
  ):
    ProjectionWriter(connection).seed(replace(original, approved_at=different_time))
  assert seeded.get(REFERENCE_SCOPE, REFERENCE, 1) == original


LIVE_OK = "fixture-s05-live-approved-cv.pdf"
LIVE_HELD = "fixture-s05-live-held-cv.pdf"
LIVE_LINE = "Live handoff rehearsal alpha"
AUDIT_LINE = "Đối soát nhật ký / audit trail reconciliation"
LIVE_COUNTS = text("""
  SELECT (SELECT count(*) FROM screening_dispositions),
    (SELECT count(*) FROM screening_approvals),
    (SELECT count(*) FROM approved_shortlist_revisions),
    (SELECT count(*) FROM sharing_publications)
""")


@dataclass(frozen=True)
class LiveReview:
  job: JobId
  source: SourceShortlistId

  @property
  def path(self) -> str:
    return f"/screening/jobs/{self.job.value}"

  def approve(self, client: TestClient, revision: int = 1) -> Response:
    return client.post(
      f"{self.path}/approve",
      headers=FORM_HEADERS,
      data={
        "expected_revision": str(revision),
        "rationale": "Evidence checked for this revision.",
      },
      follow_redirects=False,
    )


def _live_scope(alias: str = "SI_RECRUITER") -> RecruiterScope:
  scope = ACTORS[alias].scope
  assert isinstance(scope, RecruiterScope)
  return scope


def _counts(database: Database, scope: RecruiterScope) -> tuple[int, ...]:
  with database.transaction(scope) as connection:
    assert connection.execute(text("SELECT current_user")).scalar_one() == APP_LOGIN
    return tuple(connection.execute(LIVE_COUNTS).one())


def _save_disposition(client: TestClient, path: str, expected_revision: int) -> None:
  response = client.post(
    f"{path}/disposition",
    headers=FORM_HEADERS,
    data={
      "expected_revision": str(expected_revision),
      "decision": "shortlist",
      "rationale": "Reviewed the page-three audit evidence.",
    },
    follow_redirects=False,
  )
  assert response.status_code == 303


def _start_live_review(client: TestClient, database: Database, filename: str) -> LiveReview:
  fixture = Path(__file__).with_name("screening") / "fixtures" / filename
  response = upload_cv(
    client,
    SI_SHARE,
    upload_fields() | {"operation_key": uuid4().hex},
    filename=filename,
    content=fixture.read_bytes(),
  )
  assert client.get(job_location(response)).json()["status"] == "queued"
  queue = PostgresJobQueue(database)
  assert (
    run_worker(
      queue,
      HandedOffInputs(database),
      lambda _tier: DeterministicInference(),
      worker_options(["--scope", "ten_silico:pod_7p2m:2", "--once"]),
      MemorySink(),
    )
    == 0
  )
  job = JobId(response.json()["job_id"])
  detail = PostgresScreeningReview(database, MemorySink()).detail(_live_scope(), job)
  assert detail is not None and detail.evaluation is not None
  assert detail.evaluation.score == 0.85
  review = LiveReview(job, detail.shortlist)
  assert AUDIT_LINE in client.get(review.path).text
  _save_disposition(client, review.path, 0)
  return review


def _publish(client: TestClient, source: SourceShortlistId, revision: int) -> Response:
  return client.post(
    "/sharing/publish",
    headers=FORM_HEADERS,
    data={"source": source.value, "revision": str(revision)},
  )


def _assert_no_raw_text(contents: str, *additional: str) -> None:
  if any(value in contents for value in (*RAW_ONLY, LIVE_OK, LIVE_HELD, *additional)):
    pytest.fail("Raw fixture text or a credential reached the sharing boundary")


def test_live_approval_publishes_only_the_exact_guest_safe_revision(
  demo: Demo, database: Database, caplog: pytest.LogCaptureFixture
) -> None:
  caplog.set_level(logging.INFO, logger="talentflow")
  scope = _live_scope()
  reader = PostgresApprovedShortlists(database)
  client = demo.browser("SI_RECRUITER")
  assert "No approved Shortlists are available." in client.get("/sharing/").text
  assert _counts(database, scope) == (0, 0, 0, 0)

  review = _start_live_review(client, database, LIVE_OK)
  assert review.approve(client, 2).status_code == 409
  assert _counts(database, scope) == (1, 0, 0, 0)
  assert review.approve(client).status_code == 303
  detail = PostgresScreeningReview(database, MemorySink()).detail(scope, review.job)
  assert detail is not None and detail.approval is not None and detail.disposition is not None
  [approved] = reader.list_available(scope)
  assert approved.source_shortlist_id == detail.shortlist == review.source
  assert approved.revision == detail.approval.revision == detail.disposition.revision == 1
  assert approved.approved_at == detail.approval.approved_at
  assert approved.approved_by_actor_id == detail.approval.actor
  assert approved.requisition_id.value == SI_SHARE
  [candidate] = approved.candidates
  assert candidate.candidate_id == detail.record.candidate
  assert candidate.pages[2].page_number == 3 and AUDIT_LINE in candidate.pages[2].text
  assert candidate.pages[3].page_number == 4 and LIVE_LINE in candidate.pages[3].text
  _assert_no_raw_text(repr(approved))
  assert review.approve(client).status_code == 303
  assert reader.list_available(scope) == (approved,)
  assert _counts(database, scope) == (1, 1, 1, 0)

  for alias in ("SI_RECRUITER_OTHER_POD", "SI_NO_POD", "CB_T3"):
    other_scope = _live_scope(alias)
    assert reader.get(other_scope, review.source, 1) is None
    other = demo.browser(alias)
    assert review.source.value not in other.get("/sharing/").text
    denied_approval = other.post(
      f"{review.path}/approve",
      headers=FORM_HEADERS,
      data={
        "expected_revision": "1",
        "rationale": "Evidence checked for this revision.",
      },
      follow_redirects=False,
    )
    assert denied_approval.status_code == 404
    assert _publish(other, review.source, 1).status_code == 404
    assert _counts(database, other_scope) == (0, 0, 0, 0)

  picker = client.get("/sharing/").text
  assert review.source.value in picker and LIVE_LINE in picker
  assert _publish(client, review.source, 2).status_code == 404
  published = _publish(client, review.source, 1)
  assert published.status_code == 200
  invitation = re.search(r'name="invitation"[^>]*value="([^"]+)"', published.text)
  if invitation is None:
    pytest.fail("Publication created no invitation")
  invitation_path = urlsplit(html.unescape(invitation[1])).path
  token = invitation_path.rsplit("/", 1)[-1]

  guest = demo.browser()
  # An edited Disposition creates a draft while the original publication remains available.
  _save_disposition(client, review.path, 1)
  assert review.approve(client).status_code == 409
  assert reader.get(scope, review.source, 2) is None
  for _ in range(2):
    saved = guest.get(invitation_path)
    assert saved.status_code == 200
    assert all(line in saved.text for line in (AUDIT_LINE, LIVE_LINE, "Candidate A"))
    _assert_no_raw_text(saved.text, token, candidate.candidate_id.value)
  with database.transaction(scope) as connection:
    row = connection.execute(
      text("""
        SELECT p.id, p.source_shortlist_id, p.revision,
               to_jsonb(p)::text AS publication, to_jsonb(r)::text AS projection
        FROM sharing_publications p JOIN approved_shortlist_revisions r
          USING (tenant_id, source_shortlist_id, revision)
      """)
    ).one()
  assert row.source_shortlist_id == review.source.value and row.revision == 1
  assert LIVE_LINE in row.publication and row.id.startswith("shl_")
  _assert_no_raw_text(row.publication + row.projection + caplog.text, token)
  assert _counts(database, scope) == (2, 1, 1, 1)


def test_model_safe_cv_can_still_refuse_guest_approval(
  demo: Demo, database: Database, caplog: pytest.LogCaptureFixture
) -> None:
  caplog.set_level(logging.INFO, logger="talentflow")
  scope = _live_scope()
  client = demo.browser("SI_RECRUITER")
  held = _start_live_review(client, database, LIVE_HELD)
  store = PostgresScreeningReview(database, MemorySink())
  before = store.detail(scope, held.job)
  assert before is not None and before.disposition is not None
  assert before.disposition.decision is Decision.shortlist
  assert _counts(database, scope) == (1, 0, 0, 0)

  refused = held.approve(client)
  assert refused.status_code == 409
  assert "This CV could not be prepared for Guest Review." in refused.text
  assert "upload a corrected CV" in refused.text
  assert before.disposition.rationale in client.get(held.path).text
  assert store.detail(scope, held.job) == before
  assert PostgresApprovedShortlists(database).get(scope, held.source, 1) is None
  assert held.source.value not in client.get("/sharing/").text
  assert _publish(client, held.source, 1).status_code == 404
  # The Recruiter's page shows the model-safe CV, which keeps the company name guests never see.
  assert "Quillforge Ops" in refused.text
  # The record names the Candidate from Intake's name parts; the CV pages stay redacted.
  assert refused.text.count("Đắc Vân Lam") == 1
  _assert_no_raw_text(refused.text.replace("Đắc Vân Lam", ""), "Ops.join@bp02.invalid")
  _assert_no_raw_text(caplog.text, "Quillforge Ops", "Ops.join@bp02.invalid")
  assert _counts(database, scope) == (1, 0, 0, 0)


def _every_text_layer_string(content: bytes) -> tuple[str, ...]:
  return tuple(page.extract_text() for page in PdfReader(BytesIO(content)).pages)


@pytest.mark.parametrize(
  ("label", "released"), (("hidden-injection", False), ("hidden-control", True))
)
def test_hidden_text_cv_screened_by_an_earlier_reader_is_refused_for_release(
  label: str, released: bool, demo: Demo, database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
  scope = _live_scope()
  client = demo.browser("SI_RECRUITER")
  filename = reader_cv_name(label)
  response = upload_cv(
    client,
    SI_SHARE,
    upload_fields() | {"operation_key": uuid4().hex},
    filename=filename,
    content=(READER_CVS / filename).read_bytes(),
  )
  with monkeypatch.context() as earlier:
    # Every reader before the hidden-text rules returned hidden text as page text.
    earlier.setattr(worker, "read_text_pages", _every_text_layer_string)
    run_worker(
      PostgresJobQueue(database),
      HandedOffInputs(database),
      lambda _tier: DeterministicInference(),
      worker_options(["--scope", "ten_silico:pod_7p2m:2", "--once"]),
      MemorySink(),
    )
  job = JobId(response.json()["job_id"])
  detail = PostgresScreeningReview(database, MemorySink()).detail(scope, job)
  assert detail is not None and detail.evaluation is not None
  review = LiveReview(job, detail.shortlist)
  _save_disposition(client, review.path, 0)

  approval = review.approve(client)

  if released:
    assert approval.status_code == 303
    assert _counts(database, scope) == (1, 1, 1, 0)
    return
  assert approval.status_code == 409
  assert "This CV could not be prepared for Guest Review." in approval.text
  assert PostgresApprovedShortlists(database).get(scope, review.source, 1) is None
  assert _counts(database, scope) == (1, 0, 0, 0)


def test_joint_approval_rolls_back_both_writes_after_projection_insert(
  demo: Demo, database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
  scope = _live_scope()
  client = demo.browser("SI_RECRUITER")
  review = _start_live_review(client, database, LIVE_OK)
  original_insert = ProjectionWriter.insert

  def insert_then_fail(writer: ProjectionWriter, approved: ApprovedShortlist) -> None:
    original_insert(writer, approved)
    raise RuntimeError("Simulated failure after projection write")

  with monkeypatch.context() as isolated:
    isolated.setattr(ProjectionWriter, "insert", insert_then_fail)
    with pytest.raises(RuntimeError, match="Simulated failure after projection write"):
      review.approve(client)
  assert _counts(database, scope) == (1, 0, 0, 0)
  assert PostgresApprovedShortlists(database).get(scope, review.source, 1) is None
  assert review.approve(client).status_code == 303
  assert _counts(database, scope) == (1, 1, 1, 0)


def test_retry_after_withdrawal_keeps_the_live_revision_unavailable(
  demo: Demo, database: Database
) -> None:
  scope = _live_scope()
  client = demo.browser("SI_RECRUITER")
  review = _start_live_review(client, database, LIVE_OK)
  assert review.approve(client).status_code == 303
  with database.transaction(scope) as connection:
    assert ProjectionWriter(connection).withdraw(review.source, 1, withdrawn_at=datetime.now(UTC))
  assert review.approve(client).status_code == 303
  assert PostgresApprovedShortlists(database).get(scope, review.source, 1) is None
  assert _publish(client, review.source, 1).status_code == 404
  assert _counts(database, scope) == (1, 1, 1, 0)
