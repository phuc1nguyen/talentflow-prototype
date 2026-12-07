"""Panel visibility and reveal under real non-owner Postgres transactions."""

from concurrent.futures import Future, ThreadPoolExecutor
from time import monotonic, sleep

import pytest
from psycopg.errors import InsufficientPrivilege
from seed_stage07 import install_stage07
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError
from support import APP_LOGIN, CARBON_BANK, SILICO, Postgres, recruiter

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.scorecards import PostgresScorecards
from talentflow.core.scorecards import (
  DEFAULT_PANEL,
  DebriefDecision,
  ReviewConflict,
  RubricAnswer,
  RubricResponses,
)
from talentflow.core.tenancy import (
  ActorId,
  ConfidentialityTier,
  ReviewerActorScope,
  ShortlistId,
  ShortlistScope,
)

REVIEWER_A = ReviewerActorScope(CARBON_BANK, ActorId("act_3r8xn2q6"))
REVIEWER_B = ReviewerActorScope(CARBON_BANK, ActorId("act_8j3kv5t1"))
UNASSIGNED = ReviewerActorScope(CARBON_BANK, ActorId("act_6p9mv4g2"))
DEBRIEF = ActorId("act_5r8kn2w7")
GENERIC_RECRUITER = ActorId("act_4d7yr5v2")
STAGE05_SCOPE = ShortlistScope(CARBON_BANK, ShortlistId("shl_carbon_control"))
PANEL_ID = DEFAULT_PANEL.value
REVIEW_KEY = {
  "tenant": "ten_carbon_bank",
  "panel": PANEL_ID,
  "candidate": "cand_6j8pz5m4",
  "rubric": "rub_7c4zk9q2",
  "revision": 1,
}
ANSWERS_A = RubricResponses(
  RubricAnswer(5, "Described the check and corroborating output."),
  RubricAnswer(2, "Named a possible risk with no mitigation."),
)
ANSWERS_B = RubricResponses(
  RubricAnswer(3, "Gave one concrete example."),
  RubricAnswer(5, "Named a mitigation and a follow-up check."),
)
DEBRIEF_DECISION = DebriefDecision.advance_for_next_internal_review
DEBRIEF_REASON = (
  "Both rubric responses reviewed. Confirm the risk mitigation at the next discussion."
)
INSERT_ANSWER = text("""
  INSERT INTO scorecard_submissions (
    tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id, id,
    evidence_rating, evidence_reason, risk_rating, risk_reason
  ) VALUES (
    :tenant, :panel, :candidate, :rubric, :revision, :actor, :id,
    :evidence_rating, :evidence_reason, :risk_rating, :risk_reason
  )
""")
INSERT_DEBRIEF = text("""
  INSERT INTO scorecard_debriefs (tenant_id, panel_id, actor_id, decision, reason)
  VALUES (:tenant, :panel, :actor, :decision, :reason)
""")
READ_COUNTS = text("""
  SELECT
    (SELECT count(*) FROM scorecard_panels),
    (SELECT count(*) FROM scorecard_assignments),
    (SELECT count(*) FROM scorecard_submissions),
    (SELECT count(*) FROM scorecard_debriefs)
""")
FORCE_REVEAL = text("""
  UPDATE scorecard_panels SET submitted_count = required_count, revealed_at = clock_timestamp()
  WHERE tenant_id = :tenant AND id = :panel
""")


@pytest.fixture
def seeded(database: Database, postgres: Postgres) -> Database:
  install_stage07(postgres.owner_url)
  return database


def _answer(
  scope: ReviewerActorScope, answers: RubricResponses, submission_id: str
) -> dict[str, str | int]:
  return {
    **REVIEW_KEY,
    "actor": scope.actor.value,
    "id": submission_id,
    "evidence_rating": answers.evidence.rating,
    "evidence_reason": answers.evidence.reason,
    "risk_rating": answers.risk.rating,
    "risk_reason": answers.risk.reason,
  }


def _debrief(actor: ActorId = DEBRIEF) -> dict[str, str | int]:
  return {
    **REVIEW_KEY,
    "actor": actor.value,
    "decision": DEBRIEF_DECISION.value,
    "reason": DEBRIEF_REASON,
  }


def test_reveal_role_owns_only_the_limited_transition(seeded: Database) -> None:
  with seeded.transaction(REVIEWER_A) as connection:
    assert connection.execute(text("SELECT current_user")).scalar_one() == APP_LOGIN
    assert connection.get_isolation_level() == "READ COMMITTED"
    rls_count = connection.execute(
      text("""
      SELECT count(*) FROM pg_class
      WHERE relnamespace = 'public'::regnamespace
        AND relname IN ('scorecard_panels', 'scorecard_assignments',
                        'scorecard_submissions', 'scorecard_debriefs')
        AND relrowsecurity AND relforcerowsecurity
        AND NOT pg_has_role(relowner, 'MEMBER')
    """)
    ).scalar_one()
    role = connection.execute(
      text("""
      SELECT rolcanlogin, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolreplication,
             pg_has_role(oid, 'MEMBER'), pg_has_role('talentflow_app', oid, 'MEMBER')
      FROM pg_roles WHERE rolname = 'talentflow_scorecard_reveal'
    """)
    ).one()
    function = connection.execute(
      text("""
      SELECT pg_get_userbyid(proowner), prosecdef, proconfig,
             has_function_privilege(oid, 'EXECUTE')
      FROM pg_proc WHERE oid = 'app.reveal_scorecard_panel()'::regprocedure
    """)
    ).one()
    privileges = connection.execute(
      text("""
      SELECT
        has_column_privilege('scorecard_panels', 'revealed_at', 'UPDATE'),
        has_any_column_privilege('scorecard_assignments', 'INSERT, UPDATE'),
        has_any_column_privilege('scorecard_submissions', 'UPDATE'),
        has_any_column_privilege('scorecard_debriefs', 'UPDATE'),
        has_column_privilege('scorecard_submissions', 'submitted_at', 'INSERT'),
        has_column_privilege('scorecard_debriefs', 'recorded_at', 'INSERT'),
        has_column_privilege('talentflow_scorecard_reveal', 'scorecard_panels',
                             'revealed_at', 'UPDATE'),
        has_column_privilege('talentflow_scorecard_reveal', 'scorecard_panels',
                             'candidate_id', 'UPDATE'),
        has_column_privilege('talentflow_scorecard_reveal', 'scorecard_submissions',
                             'evidence_reason', 'SELECT'),
        has_any_column_privilege('talentflow_scorecard_reveal', 'scorecard_submissions', 'INSERT'),
        has_schema_privilege('talentflow_scorecard_reveal', 'app', 'CREATE')
    """)
    ).one()
  assert rls_count == 4
  assert tuple(role) == (False,) * 8
  assert tuple(function) == (
    "talentflow_scorecard_reveal",
    True,
    ["search_path=pg_catalog, pg_temp"],
    False,
  )
  assert tuple(privileges) == (
    False,
    False,
    False,
    False,
    False,
    False,
    True,
    False,
    False,
    False,
    False,
  )


@pytest.mark.parametrize(
  ("field", "value"),
  [
    ("tenant", SILICO.value),
    ("panel", "pan_other"),
    ("candidate", "cand_other"),
    ("rubric", "rub_other"),
    ("revision", 2),
    ("actor", REVIEWER_B.actor.value),
  ],
)
def test_assignment_requires_the_exact_persisted_key(
  seeded: Database, field: str, value: str | int
) -> None:
  data = _answer(REVIEWER_A, ANSWERS_A, "scd_exact_assignment")
  with pytest.raises(DBAPIError) as denied, seeded.transaction(REVIEWER_A) as connection:
    connection.execute(INSERT_ANSWER, {**data, field: value})
  assert isinstance(denied.value.orig, InsufficientPrivilege)
  with seeded.transaction(REVIEWER_A) as connection:
    assert tuple(connection.execute(READ_COUNTS).one()) == (1, 1, 0, 0)
    connection.execute(INSERT_ANSWER, data)
    assert tuple(connection.execute(READ_COUNTS).one()) == (1, 1, 1, 0)


def test_only_the_assigned_reviewer_or_scoped_debrief_recruiter_can_open_the_panel(
  seeded: Database,
) -> None:
  review = PostgresScorecards(seeded)
  allowed = recruiter(tenant=CARBON_BANK, clearance=ConfidentialityTier.restricted)
  a = review.submit(REVIEWER_A, DEFAULT_PANEL, 1, ANSWERS_A)
  assert review.review(REVIEWER_A, DEFAULT_PANEL).submissions == (a,)
  assert review.review(REVIEWER_B, DEFAULT_PANEL).submissions == ()
  pending = review.review(allowed, DEFAULT_PANEL, recruiter_actor=DEBRIEF)
  assert (pending.submitted_count, pending.revealed_at, pending.submissions) == (1, None, ())
  with (
    pytest.raises(DBAPIError) as too_early,
    seeded.transaction(allowed, debrief_actor=DEBRIEF) as connection,
  ):
    connection.execute(INSERT_DEBRIEF, _debrief())
  assert isinstance(too_early.value.orig, InsufficientPrivilege)

  b = review.submit(REVIEWER_B, DEFAULT_PANEL, 1, ANSWERS_B)
  complete = review.review(allowed, DEFAULT_PANEL, recruiter_actor=DEBRIEF)
  assert complete.revealed_at is not None
  assert set(complete.submissions) == {a, b}
  saved = review.save_debrief(allowed, DEFAULT_PANEL, DEBRIEF, DEBRIEF_DECISION, DEBRIEF_REASON)
  assert review.review(allowed, DEFAULT_PANEL, recruiter_actor=DEBRIEF).debrief == saved

  for scope, debrief_actor in (
    (UNASSIGNED, None),
    (STAGE05_SCOPE, None),
    (recruiter(tenant=CARBON_BANK), None),
    (recruiter(tenant=CARBON_BANK), GENERIC_RECRUITER),
    (recruiter(tenant=CARBON_BANK, clearance=ConfidentialityTier.standard), DEBRIEF),
    (recruiter(tenant=SILICO), DEBRIEF),
  ):
    with seeded.transaction(scope, debrief_actor=debrief_actor) as connection:
      assert tuple(connection.execute(READ_COUNTS).one()) == (0, 0, 0, 0)
    with (
      pytest.raises(DBAPIError) as write_denied,
      seeded.transaction(scope, debrief_actor=debrief_actor) as connection,
    ):
      connection.execute(INSERT_ANSWER, _answer(REVIEWER_A, ANSWERS_A, "scd_denied"))
    assert isinstance(write_denied.value.orig, InsufficientPrivilege)
    with (
      pytest.raises(DBAPIError) as reveal_denied,
      seeded.transaction(scope, debrief_actor=debrief_actor) as connection,
    ):
      connection.execute(FORCE_REVEAL, REVIEW_KEY)
    assert isinstance(reveal_denied.value.orig, InsufficientPrivilege)
    with (
      pytest.raises(DBAPIError) as debrief_denied,
      seeded.transaction(scope, debrief_actor=debrief_actor) as connection,
    ):
      connection.execute(INSERT_DEBRIEF, _debrief())
    assert isinstance(debrief_denied.value.orig, InsufficientPrivilege)


def test_unassigned_reviewer_cannot_submit_under_their_own_identity(seeded: Database) -> None:
  with pytest.raises(DBAPIError) as denied, seeded.transaction(UNASSIGNED) as connection:
    identity = connection.execute(text("SELECT current_user, app.actor_id()")).one()
    assert tuple(identity) == (APP_LOGIN, UNASSIGNED.actor.value)
    connection.execute(INSERT_ANSWER, _answer(UNASSIGNED, ANSWERS_A, "scd_unassigned"))
  assert isinstance(denied.value.orig, InsufficientPrivilege)


def test_ordinary_recruiter_cannot_record_a_debrief_under_their_own_identity(
  seeded: Database,
) -> None:
  review = PostgresScorecards(seeded)
  scope = recruiter(tenant=CARBON_BANK)
  review.submit(REVIEWER_A, DEFAULT_PANEL, 1, ANSWERS_A)
  review.submit(REVIEWER_B, DEFAULT_PANEL, 1, ANSWERS_B)
  complete = review.review(scope, DEFAULT_PANEL, recruiter_actor=DEBRIEF)
  assert complete.revealed_at is not None
  assert complete.debrief is None

  with (
    pytest.raises(DBAPIError) as denied,
    seeded.transaction(scope, debrief_actor=GENERIC_RECRUITER) as connection,
  ):
    identity = connection.execute(text("SELECT current_user, app.debrief_actor_id()")).one()
    assert tuple(identity) == (APP_LOGIN, GENERIC_RECRUITER.value)
    connection.execute(INSERT_DEBRIEF, _debrief(GENERIC_RECRUITER))
  assert isinstance(denied.value.orig, InsufficientPrivilege)
  assert review.review(scope, DEFAULT_PANEL, recruiter_actor=DEBRIEF) == complete


def test_repeat_seed_preserves_completed_panel_and_refuses_fixture_drift(
  seeded: Database, postgres: Postgres, monkeypatch: pytest.MonkeyPatch
) -> None:
  review = PostgresScorecards(seeded)
  scope = recruiter(tenant=CARBON_BANK, clearance=ConfidentialityTier.restricted)
  a = review.submit(REVIEWER_A, DEFAULT_PANEL, 1, ANSWERS_A)
  b = review.submit(REVIEWER_B, DEFAULT_PANEL, 1, ANSWERS_B)
  debrief = review.save_debrief(scope, DEFAULT_PANEL, DEBRIEF, DEBRIEF_DECISION, DEBRIEF_REASON)
  complete = review.review(scope, DEFAULT_PANEL, recruiter_actor=DEBRIEF)
  assert set(complete.submissions) == {a, b}
  assert complete.revealed_at is not None
  assert complete.debrief == debrief

  install_stage07(postgres.owner_url)
  assert review.review(scope, DEFAULT_PANEL, recruiter_actor=DEBRIEF) == complete

  monkeypatch.setattr("seed_stage07.DOSSIER", "Changed synthetic dossier.")
  with pytest.raises(ValueError, match="The stored synthetic panel conflicts with the fixture"):
    install_stage07(postgres.owner_url)
  assert review.review(scope, DEFAULT_PANEL, recruiter_actor=DEBRIEF) == complete


def _insert_b(database: Database, pid: Future[int]) -> None:
  with database.transaction(REVIEWER_B) as second:
    second.execute(text("SET LOCAL lock_timeout = '8s'"))
    pid.set_result(second.execute(text("SELECT pg_backend_pid()")).scalar_one())
    second.execute(INSERT_ANSWER, _answer(REVIEWER_B, ANSWERS_B, "scd_concurrent_b"))


def _wait_for_overlap(monitor: Connection, first_pid: int, second_pid: int) -> None:
  deadline = monotonic() + 5
  while monotonic() < deadline:
    blockers = monitor.execute(
      text("SELECT pg_blocking_pids(:waiting_pid)"), {"waiting_pid": second_pid}
    ).scalar_one()
    if first_pid in blockers:
      return
    sleep(0.02)
  pytest.fail("The second submission did not wait for the first panel transaction")


def test_concurrent_submissions_persist_and_reveal_once(
  seeded: Database, postgres: Postgres
) -> None:
  review = PostgresScorecards(seeded)
  with ThreadPoolExecutor(max_workers=1) as pool:
    with seeded.transaction(REVIEWER_A) as first:
      first_pid = first.execute(text("SELECT pg_backend_pid()")).scalar_one()
      first.execute(INSERT_ANSWER, _answer(REVIEWER_A, ANSWERS_A, "scd_concurrent_a"))
      pid = Future[int]()
      second = pool.submit(_insert_b, seeded, pid)
      with seeded.transaction(REVIEWER_B) as monitor:
        _wait_for_overlap(monitor, first_pid, pid.result(timeout=5))
        assert tuple(monitor.execute(READ_COUNTS).one()) == (1, 1, 0, 0)
      pending = review.review(REVIEWER_B, DEFAULT_PANEL)
      assert (pending.submitted_count, pending.revealed_at, pending.submissions) == (0, None, ())
    second.result(timeout=8)

  fresh = Database(postgres.app_url)
  try:
    stored = PostgresScorecards(fresh)
    complete = stored.review(REVIEWER_B, DEFAULT_PANEL)
    assert complete.submitted_count == complete.required_count == 2
    assert complete.revealed_at is not None
    by_actor = {card.actor: card for card in complete.submissions}
    assert len(complete.submissions) == 2
    assert {actor: card.responses for actor, card in by_actor.items()} == {
      REVIEWER_A.actor: ANSWERS_A,
      REVIEWER_B.actor: ANSWERS_B,
    }
    assert stored.submit(REVIEWER_A, DEFAULT_PANEL, 1, ANSWERS_A) == by_actor[REVIEWER_A.actor]
    assert stored.submit(REVIEWER_B, DEFAULT_PANEL, 1, ANSWERS_B) == by_actor[REVIEWER_B.actor]
    with pytest.raises(ReviewConflict):
      stored.submit(REVIEWER_A, DEFAULT_PANEL, 1, ANSWERS_B)
    assert stored.review(REVIEWER_A, DEFAULT_PANEL) == complete
  finally:
    fresh.dispose()
