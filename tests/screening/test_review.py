"""Recruiter review through the HTTP app and scoped Postgres application login."""

import html
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from intake.test_stage04_http import (
  CB_SCREEN,
  FORM_HEADERS,
  SI_SHARE,
  Demo,
  job_location,
  upload_cv,
  upload_fields,
)
from intake.test_stage04_http import demo as demo
from psycopg.errors import CheckViolation, InsufficientPrivilege
from sqlalchemy import Executable, delete, insert, text, update
from sqlalchemy.exc import DatabaseError, IntegrityError
from support import ACTORS, APP_LOGIN, SAMPLE_CVS, Postgres

from talentflow.adapters.cli.screening.worker import run_worker, worker_options
from talentflow.adapters.inference.screening.mock import MODEL, DeterministicInference
from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.intake.store import IntakeStore
from talentflow.adapters.postgres.screening import (
  BoundScreeningApprovals,
  PostgresJobQueue,
  PostgresScreeningReview,
)
from talentflow.adapters.postgres.screening.tables import approvals, dispositions
from talentflow.adapters.postgres.screening_handoff import HandedOffInputs, hand_off_to_screening
from talentflow.adapters.postgres.shortlists.seed import seed_stage05
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.screening.inference import LOCAL, EvaluationPolicy, Reply, Scored
from talentflow.core.screening.review import Approval, Decision, Disposition, ReviewFailure
from talentflow.core.tenancy import (
  ActorId,
  JobId,
  RecruiterScope,
  ReviewerActorScope,
  Scope,
  ShortlistId,
  ShortlistScope,
)

FIXTURES = SAMPLE_CVS
HIGH = "fixture-s04-si-high-cv.pdf"
LOW = "fixture-s04-si-low-cv.pdf"


def _poll(database: Database, worker: str) -> None:
  queue = PostgresJobQueue(database)
  assert (
    run_worker(
      queue,
      HandedOffInputs(IntakeStore(database, hand_off_to_screening(MemorySink()))),
      lambda _tier: DeterministicInference(),
      worker_options(["--scope", worker, "--once"]),
      MemorySink(),
    )
    == 0
  )


def _submit(browser: TestClient, requisition: str, fixture: str, tier: int) -> tuple[str, str]:
  fields = upload_fields() | {
    "confidentiality_tier": str(tier),
    "operation_key": uuid4().hex,
  }
  accepted = upload_cv(
    browser, requisition, fields, filename=fixture, content=(FIXTURES / fixture).read_bytes()
  )
  status_url = job_location(accepted)
  return status_url, f"/screening/jobs/{accepted.json()['job_id']}"


def _save(
  browser: TestClient, url: str, data: dict[str, str], *, headers: dict[str, str] = FORM_HEADERS
) -> int:
  return browser.post(url, headers=headers, data=data, follow_redirects=False).status_code


@pytest.mark.parametrize(
  ("alias", "requisition", "tier", "worker", "denied"),
  [
    (
      "SI_RECRUITER",
      SI_SHARE,
      1,
      "ten_silico:pod_7p2m:2",
      ["SI_RECRUITER_OTHER_POD", "SI_NO_POD", "CB_T3"],
    ),
    ("CB_T3", CB_SCREEN, 3, "ten_carbon_bank::3", ["CB_T2", "SI_RECRUITER"]),
  ],
)
def test_recruiter_sees_evidence_saves_and_approves_exact_revision(
  demo: Demo,
  database: Database,
  alias: str,
  requisition: str,
  tier: int,
  worker: str,
  denied: list[str],
) -> None:
  browser = demo.browser(alias)
  status_url, url = _submit(browser, requisition, HIGH, tier)
  assert "Open screening review" in browser.get(status_url, headers={"Accept": "text/html"}).text
  assert url in browser.get("/screening/").text
  assert "Queued" in browser.get(url).text
  _poll(database, worker)

  review = browser.get(url)
  assert review.status_code == 200 and review.headers["Cache-Control"] == "no-store"
  assert '<span class="num">0.85</span> Strong' in review.text
  assert f"Model <code>{MODEL}</code>" in review.text
  assert "Model-safe text after Redaction" in review.text
  assert "Page 3" in review.text and "Đối soát nhật ký / audit trail reconciliation" in review.text
  assert "Continuity" in review.text and "Awaiting recruiter decision" in review.text
  disposition = {
    "expected_revision": "0",
    "decision": "shortlist",
    "rationale": "The audit evidence meets the review criteria.",
  }
  approve = {
    "expected_revision": "1",
    "rationale": "Verified the selected revision.",
  }
  assert _save(browser, f"{url}/approve", approve) == 409
  assert _save(browser, f"{url}/disposition", disposition, headers={}) == 403
  assert (
    _save(browser, f"{url}/disposition", disposition, headers={"Origin": "http://outside.invalid"})
    == 403
  )
  assert _save(browser, f"{url}/disposition", disposition | {"rationale": "  "}) == 422
  assert _save(browser, f"{url}/disposition", disposition) == 303
  assert _save(browser, f"{url}/disposition", disposition) == 409

  for denied_alias in denied:
    outsider = demo.browser(denied_alias)
    assert outsider.get(status_url).status_code == 404
    assert outsider.get(url).status_code == 404
    assert url not in outsider.get("/screening/").text
    assert _save(outsider, f"{url}/approve", approve) == 404
    assert _save(outsider, f"{url}/disposition", disposition) == 404

  # The bound writer also respects a narrower supplied scope on a broader transaction.
  with database.transaction(ACTORS[alias].scope) as conn:
    if alias == "CB_T3":
      narrower = ACTORS["CB_T2"].scope
      assert isinstance(narrower, RecruiterScope)
      denied_approval = BoundScreeningApprovals(conn).approve(
        narrower, ACTORS["CB_T2"].actor_id, JobId(url.split("/")[-1]), 1, approve["rationale"]
      )
      assert denied_approval is ReviewFailure.unavailable

  assert "Approve revision 1" in browser.get(url).text
  assert _save(browser, f"{url}/approve", approve) == 303
  actor = ACTORS[alias]
  scope = actor.scope
  assert isinstance(scope, RecruiterScope)
  store = PostgresScreeningReview(database, MemorySink())
  job_id = JobId(url.split("/")[-1])
  first = store.detail(scope, job_id)
  assert first is not None and first.disposition is not None and first.approval is not None
  assert first.disposition.actor == first.approval.actor == actor.actor_id
  assert first.disposition.revision == first.approval.revision == 1
  assert (
    first.approval.shortlist == first.shortlist
    and first.approval.candidate == first.record.candidate
  )
  assert first.disposition.recorded_at <= first.approval.approved_at
  assert first.disposition.rationale == disposition["rationale"]
  assert first.approval.rationale == approve["rationale"]
  assert "Approved revision</dt><dd>1" in browser.get(url).text
  assert _save(browser, f"{url}/approve", approve) == 303
  assert _save(browser, f"{url}/approve", approve | {"rationale": "Modified approval."}) == 409
  assert (
    store.approve(scope, ActorId("act_second_recruiter"), job_id, 1, approve["rationale"])
    is ReviewFailure.conflict
  )
  assert store.detail(scope, job_id) == first

  assert _save(browser, f"{url}/disposition", disposition | {"expected_revision": "1"}) == 303
  assert _save(browser, f"{url}/approve", approve) == 409
  assert "Approve revision 2" in browser.get(url).text
  current = store.detail(scope, job_id)
  assert (
    current is not None and current.disposition is not None and current.disposition.revision == 2
  )
  assert current.approval is None
  with database.transaction(scope) as conn:
    assert conn.execute(text("SELECT revision FROM screening_approvals")).scalar_one() == 1
    assert conn.execute(text("SELECT revision FROM approved_shortlist_revisions")).scalar_one() == 1
  with database.transaction(ShortlistScope(scope.tenant, ShortlistId("shl_unrelated"))) as conn:
    assert conn.execute(text("SELECT count(*) FROM screening_dispositions")).scalar_one() == 0
    assert conn.execute(text("SELECT count(*) FROM screening_approvals")).scalar_one() == 0


def test_insufficient_fit_has_no_automatic_decision_or_delivery(
  demo: Demo, database: Database, postgres: Postgres
) -> None:
  browser = demo.browser("SI_RECRUITER")
  _, url = _submit(browser, SI_SHARE, LOW, 1)
  scope = ACTORS["SI_RECRUITER"].scope
  counts = text("""
    SELECT (SELECT count(*) FROM screening_dispositions),
      (SELECT count(*) FROM screening_approvals),
      (SELECT count(*) FROM sharing_publications)
  """)
  with database.transaction(scope) as conn:
    before = tuple(conn.execute(counts).one())
  assert before == (0, 0, 0)
  _poll(database, "ten_silico:pod_7p2m:2")
  with database.transaction(scope) as conn:
    assert tuple(conn.execute(counts).one()) == before
    assert conn.execute(text("SELECT count(*) FROM screening_evaluations")).scalar_one() == 1
  with postgres.app_without_scope() as conn:
    assert conn.execute(text("SELECT to_regclass('public.outbox_emails')")).scalar_one() is None

  page = browser.get(url)
  assert '<span class="num">0.25</span> Insufficient' in page.text
  assert "Awaiting recruiter decision" in page.text
  fields = {
    "expected_revision": "0",
    "rationale": "Ask for more evidence.",
  }
  assert _save(browser, f"{url}/disposition", fields | {"decision": "hold"}) == 303
  assert _save(browser, f"{url}/approve", fields | {"expected_revision": "1"}) == 409
  with database.transaction(scope) as conn:
    assert tuple(conn.execute(counts).one()) == (1, 0, 0)
    assert conn.execute(text("SELECT decision FROM screening_dispositions")).scalar_one() == "hold"


def test_approval_joins_the_caller_transaction_and_serializes_revision_edits(
  demo: Demo, database: Database
) -> None:
  browser = demo.browser("SI_RECRUITER")
  _, url = _submit(browser, SI_SHARE, HIGH, 1)
  _poll(database, "ten_silico:pod_7p2m:2")
  actor = ACTORS["SI_RECRUITER"]
  scope = actor.scope
  assert isinstance(scope, RecruiterScope)
  job = JobId(url.split("/")[-1])
  store = PostgresScreeningReview(database, MemorySink())

  def save() -> Disposition | ReviewFailure:
    return store.save_disposition(
      scope, actor.actor_id, job, 0, Decision.shortlist, "Audit checked."
    )

  with ThreadPoolExecutor(max_workers=2) as executor:
    first, second = executor.submit(save), executor.submit(save)
    results = [first.result(), second.result()]
  assert sum(isinstance(result, Disposition) for result in results) == 1
  assert results.count(ReviewFailure.conflict) == 1

  class ProjectionRefused(Exception):
    pass

  with pytest.raises(ProjectionRefused), database.transaction(scope) as conn:
    approval = BoundScreeningApprovals(conn).approve(scope, actor.actor_id, job, 1, "Confirmed.")
    assert isinstance(approval, Approval)
    assert conn.execute(text("SELECT count(*) FROM screening_approvals")).scalar_one() == 1
    raise ProjectionRefused

  current = store.detail(scope, job)
  assert current is not None and current.disposition is not None and current.approval is None
  assert isinstance(store.approve(scope, actor.actor_id, job, 1, "Confirmed."), Approval)


def test_stage05_guest_link_does_not_authorize_stage04(demo: Demo, database: Database) -> None:
  seed_stage05(database)
  recruiter = demo.browser("SI_RECRUITER")
  status_url, url = _submit(recruiter, SI_SHARE, HIGH, 1)
  _poll(database, "ten_silico:pod_7p2m:2")
  publish = recruiter.post(
    "/sharing/publish",
    headers=FORM_HEADERS,
    data={"source": "ssl_7f2pk4x8", "revision": "1"},
  )
  match = re.search(r'name="invitation"[^>]*value="([^"]+)"', publish.text)
  if match is None:
    pytest.fail("The seeded Stage 05 publication did not issue an invitation.")
  invitation = urlsplit(html.unescape(match[1])).path
  guest = demo.browser()
  shared = guest.get(invitation)
  assert shared.status_code == 200 and "audit trail reconciliation" in shared.text
  assert guest.get(status_url).status_code == 401
  assert guest.get(url).status_code == 401
  assert _save(guest, f"{url}/disposition", {"expected_revision": "0", "decision": "hold"}) == 401
  assert _save(guest, f"{url}/approve", {"expected_revision": "1", "rationale": "Guest."}) == 401


REVIEW_COUNTS = text("""
  SELECT (SELECT count(*) FROM screening_dispositions
      WHERE tenant_id = :tenant_id AND job_id = :job_id),
    (SELECT count(*) FROM screening_approvals WHERE tenant_id = :tenant_id AND job_id = :job_id)
""")


def _completed_review(
  demo: Demo, database: Database, alias: str, requisition: str, tier: int, worker: str
) -> tuple[RecruiterScope, dict[str, str]]:
  actor = ACTORS[alias]
  scope = actor.scope
  assert isinstance(scope, RecruiterScope)
  _, url = _submit(demo.browser(alias), requisition, HIGH, tier)
  _poll(database, worker)
  return scope, {
    "tenant_id": scope.tenant.value,
    "job_id": url.rsplit("/", 1)[-1],
    "actor_id": actor.actor_id.value,
    "rationale": "Checked the cited evidence.",
  }


def _expect_write_denied(
  database: Database, scope: Scope, statement: Executable, *, message: str
) -> None:
  with pytest.raises(DatabaseError, match=message) as denied, database.transaction(scope) as conn:
    conn.execute(statement)
  assert isinstance(denied.value.orig, InsufficientPrivilege)


@pytest.mark.parametrize(
  ("alias", "requisition", "tier", "worker", "outsiders"),
  [
    pytest.param(
      "SI_RECRUITER",
      SI_SHARE,
      1,
      "ten_silico:pod_7p2m:2",
      ("CB_T3", "SI_RECRUITER_OTHER_POD", "SI_NO_POD"),
      id="silico-tenant-and-pod",
    ),
    pytest.param(
      "CB_T3",
      CB_SCREEN,
      3,
      "ten_carbon_bank::3",
      ("SI_RECRUITER", "CB_T2"),
      id="carbon-bank-tenant-and-clearance",
    ),
  ],
)
def test_app_role_review_policies_scope_both_tables(
  demo: Demo,
  database: Database,
  alias: str,
  requisition: str,
  tier: int,
  worker: str,
  outsiders: tuple[str, ...],
) -> None:
  scope, review = _completed_review(demo, database, alias, requisition, tier, worker)
  with database.transaction(scope) as conn:
    assert conn.scalar(text("SELECT current_user")) == APP_LOGIN
    conn.execute(insert(dispositions).values(**review, revision=1, decision="shortlist"))
    conn.execute(insert(approvals).values(**review, revision=1))
    conn.execute(insert(dispositions).values(**review, revision=2, decision="shortlist"))
    assert tuple(conn.execute(REVIEW_COUNTS, review).one()) == (2, 1)

  denied_scopes: tuple[Scope, ...] = (
    *(ACTORS[outsider].scope for outsider in outsiders),
    ShortlistScope(scope.tenant, ShortlistId("shl_scope_probe")),
    ReviewerActorScope(scope.tenant, ActorId("act_scope_probe")),
  )
  for denied_scope in denied_scopes:
    with database.transaction(denied_scope) as conn:
      assert tuple(conn.execute(REVIEW_COUNTS, review).one()) == (0, 0), denied_scope
    _expect_write_denied(
      database,
      denied_scope,
      insert(dispositions).values(**review, revision=3, decision="shortlist"),
      message='row-level security policy for table "screening_dispositions"',
    )
    _expect_write_denied(
      database,
      denied_scope,
      insert(approvals).values(**review, revision=2),
      message='row-level security policy for table "screening_approvals"',
    )

  # These same inserts are eligible under the Recruiter's scope, in this order.
  with database.transaction(scope) as conn:
    assert tuple(conn.execute(REVIEW_COUNTS, review).one()) == (2, 1)
    conn.execute(insert(approvals).values(**review, revision=2))
    conn.execute(insert(dispositions).values(**review, revision=3, decision="shortlist"))
    assert tuple(conn.execute(REVIEW_COUNTS, review).one()) == (3, 2)


def test_app_role_review_history_is_append_only_and_approval_requires_current_shortlist(
  demo: Demo, database: Database
) -> None:
  scope, review = _completed_review(
    demo, database, "SI_RECRUITER", SI_SHARE, 1, "ten_silico:pod_7p2m:2"
  )
  with database.transaction(scope) as conn:
    conn.execute(insert(dispositions).values(**review, revision=1, decision="shortlist"))
    conn.execute(insert(dispositions).values(**review, revision=2, decision="hold"))

  # Neither revision has an existing approval. Only the latest revision is on hold.
  for revision in (1, 2):
    _expect_write_denied(
      database,
      scope,
      insert(approvals).values(**review, revision=revision),
      message='row-level security policy for table "screening_approvals"',
    )

  with database.transaction(scope) as conn:
    assert tuple(conn.execute(REVIEW_COUNTS, review).one()) == (2, 0)
    conn.execute(insert(dispositions).values(**review, revision=3, decision="shortlist"))

  forged_time = "2026-01-01T00:00:00Z"
  _expect_write_denied(
    database,
    scope,
    insert(dispositions).values(
      **review, revision=4, decision="shortlist", recorded_at=forged_time
    ),
    message="permission denied for table screening_dispositions",
  )
  _expect_write_denied(
    database,
    scope,
    insert(approvals).values(**review, revision=3, approved_at=forged_time),
    message="permission denied for table screening_approvals",
  )

  with database.transaction(scope) as conn:
    conn.execute(insert(approvals).values(**review, revision=3))

  for table in (dispositions, approvals):
    target = (table.c.tenant_id == review["tenant_id"], table.c.job_id == review["job_id"])
    _expect_write_denied(
      database,
      scope,
      update(table).where(*target).values(rationale="Attempt to rewrite history."),
      message=f"permission denied for table {table.name}",
    )
    _expect_write_denied(
      database,
      scope,
      delete(table).where(*target),
      message=f"permission denied for table {table.name}",
    )

  with database.transaction(scope) as conn:
    assert tuple(conn.execute(REVIEW_COUNTS, review).one()) == (3, 1)


def test_app_role_intake_allows_clearance_marker_only_on_tier_three(
  demo: Demo, database: Database
) -> None:
  _, high_url = _submit(demo.browser("CB_T3"), CB_SCREEN, HIGH, 3)
  _, low_url = _submit(demo.browser("CB_T2"), CB_SCREEN, LOW, 2)
  scope = ACTORS["CB_T3"].scope
  clone_upload = text("""
    INSERT INTO intake_cv_uploads (
      tenant_id, requester_id, operation_key, candidate_id, pod_id, confidentiality_tier,
      requisition_id, filename, pdpa_consent_ts, policy_version, criteria, clearance_marker,
      fingerprint, job_id
    )
    SELECT tenant_id, requester_id, :key, candidate_id, pod_id, confidentiality_tier,
      requisition_id, filename, pdpa_consent_ts, policy_version, criteria, 'exec_band_L9',
      fingerprint, 'job_marker_probe'
    FROM intake_cv_uploads WHERE job_id = :job
    RETURNING confidentiality_tier
  """)
  probe = {"key": uuid4().hex}

  with pytest.raises(IntegrityError) as denied, database.transaction(scope) as conn:
    conn.execute(clone_upload, probe | {"job": low_url.rsplit("/", 1)[-1]})
  assert isinstance(denied.value.orig, CheckViolation)
  assert denied.value.orig.diag.table_name == "intake_cv_uploads"

  # The probe has no Screening Job, so it is rolled back before the deferred key is checked.
  with database.transaction(scope) as conn:
    attempt = conn.begin_nested()
    cloned = conn.execute(clone_upload, probe | {"job": high_url.rsplit("/", 1)[-1]})
    assert cloned.scalar_one() == 3
    attempt.rollback()


class CitesOnly:
  """Cites the mock's Evidence for the named criteria alone."""

  def __init__(self, *keys: str) -> None:
    self.keys = keys

  def evaluate(self, pages: tuple[str, ...], policy: EvaluationPolicy) -> Reply:
    found = DeterministicInference().evaluate(pages, policy).outcome
    assert isinstance(found, Scored)
    cited = tuple(evidence for evidence in found.matched if evidence.criterion in self.keys)
    return Reply(Scored(cited, "synthetic-fixed-model"), LOCAL)


@pytest.mark.parametrize(
  ("cited", "score", "band", "reasoned"),
  [
    (("sql", "queue", "audit"), 0.85, "strong", False),
    (("queue", "audit"), 0.6, "partial", False),
    (("queue",), 0.35, "low", True),
    ((), 0.0, "insufficient", True),
  ],
)
def test_the_server_requires_a_20_character_rationale_for_low_and_insufficient_bands(
  demo: Demo, database: Database, cited: tuple[str, ...], score: float, band: str, reasoned: bool
) -> None:
  browser = demo.browser("SI_RECRUITER")
  _, url = _submit(browser, SI_SHARE, HIGH, 1)
  run_worker(
    PostgresJobQueue(database),
    HandedOffInputs(IntakeStore(database, hand_off_to_screening(MemorySink()))),
    lambda _tier: CitesOnly(*cited),
    worker_options(["--scope", "ten_silico:pod_7p2m:2", "--once"]),
    MemorySink(),
  )
  assert f'<span class="num">{score:.2f}</span> {band.capitalize()}' in browser.get(url).text
  short = {"expected_revision": "0", "decision": "hold", "rationale": "  Needs a closer look  "}

  refused = browser.post(f"{url}/disposition", headers=FORM_HEADERS, data=short)

  saved = text("SELECT count(*) FROM screening_dispositions")
  with database.transaction(ACTORS["SI_RECRUITER"].scope) as conn:
    count = conn.execute(saved).scalar_one()
  if not reasoned:
    assert refused.status_code == 200 and count == 1, "a 19-character rationale is enough"
    return
  assert refused.status_code == 422 and count == 0
  assert f"This Evaluation is {band}: enter a rationale of at least 20 characters" in refused.text
  assert 'aria-invalid="true"' in refused.text and "Needs a closer look" in refused.text
  assert '<option value="hold" selected>' in refused.text
  enough = short | {"rationale": "Needs a closer look."}
  assert _save(browser, f"{url}/disposition", enough) == 303


def test_each_evidence_page_link_scrolls_to_its_quote_on_that_page(
  demo: Demo, database: Database
) -> None:
  browser = demo.browser("SI_RECRUITER")
  _, url = _submit(browser, SI_SHARE, HIGH, 1)
  _poll(database, "ten_silico:pod_7p2m:2")

  page = browser.get(url).text

  links = re.findall(
    r'<blockquote class="quote">(.*?)</blockquote>\s*'
    r'<a class="chip page-link" href="#([\w-]+)">Page (\d+)</a>',
    page,
    re.S,
  )
  assert len(links) == 3
  for quote, anchor, number in links:
    cv_page = re.search(rf'<article class="cv-page" id="page-{number}">(.*?)</article>', page, re.S)
    assert cv_page is not None, f"page {number} is not on the page"
    mark = re.search(rf'<mark id="{anchor}">(.*?)</mark>', cv_page.group(1), re.S)
    assert mark is not None, f"#{anchor} is not on page {number}"
    assert html.unescape(mark.group(1)).split() == html.unescape(quote).split()
  assert "Read 4 of 4 pages" in page


def test_the_job_list_filters_by_band_and_job_state(demo: Demo, database: Database) -> None:
  browser = demo.browser("SI_RECRUITER")
  _, screened = _submit(browser, SI_SHARE, HIGH, 1)
  _poll(database, "ten_silico:pod_7p2m:2")
  _, queued = _submit(browser, SI_SHARE, LOW, 1)

  everything = browser.get("/screening/").text
  strong = browser.get("/screening/?band=strong").text
  low = browser.get("/screening/?band=low").text
  waiting = browser.get("/screening/?state=queued").text

  assert screened in everything and queued in everything
  assert '<span class="num">0.85</span> Strong' in everything
  assert screened in strong and queued not in strong and "1 of 2 Screening Jobs" in strong
  assert screened not in low and queued not in low and "No Screening Jobs match" in low
  assert queued in waiting and screened not in waiting
  assert browser.get("/screening/?band=excellent").status_code == 422
