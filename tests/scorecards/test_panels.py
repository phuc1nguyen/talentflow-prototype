"""Blind Panels through the real store and the app login, so row-level security is in the loop."""

import secrets
import threading
from collections.abc import Callable
from datetime import timedelta
from functools import partial
from typing import Any, cast

import pytest
import sqlalchemy
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from support import ACTORS, CARBON_BANK, SILICO, Postgres, seed_rubrics

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.panel_sources import ApprovedPanelSources
from talentflow.adapters.postgres.scorecards import PostgresPanels
from talentflow.adapters.postgres.scorecards.tables import metadata
from talentflow.adapters.postgres.shortlists import PostgresApprovedShortlists
from talentflow.adapters.postgres.shortlists.seed import CARBON_SCOPE, seed_stage05
from talentflow.adapters.postgres.shortlists.seed_input import BILINGUAL_NAME_PARTS
from talentflow.adapters.telemetry.json_lines import event_json
from talentflow.adapters.telemetry.memory import MemorySink
from talentflow.core.scorecards.model import (
  CloseFailure,
  CreatedPanel,
  CreateFailure,
  Debrief,
  DebriefFailure,
  DebriefId,
  Decision,
  GuestPanel,
  OpenFailure,
  OperationKey,
  PanelId,
  PanelPage,
  PanelSource,
  Rating,
  Ratings,
  Reason,
  Reveal,
  RevealCause,
  Revealed,
  SubmitFailure,
  Submitted,
  ratings_for,
)
from talentflow.core.tenancy import (
  ActorId,
  AssignmentScope,
  CandidateId,
  ConfidentialityTier,
  RecruiterScope,
  SourceShortlistId,
)

RECRUITER = ACTORS["SI_RECRUITER"]
SCOPE = RECRUITER.scope
OWNER = RECRUITER.actor_id
COLLEAGUE = ActorId("act_3h8kq2w5")
SOURCE = SourceShortlistId("ssl_7f2pk4x8")
CANDIDATE = CandidateId("cand_9v3bn8h6")
CARBON_OWNER = ActorId("act_5y4js6t8")
LABELS = ("Reviewer A", "Reviewer B")


def key() -> OperationKey:
  return OperationKey(secrets.token_hex(16))


@pytest.fixture
def sink() -> MemorySink:
  return MemorySink()


@pytest.fixture
def panels(database: Database, postgres: Postgres, sink: MemorySink) -> PostgresPanels:
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      text("""
        INSERT INTO client_pods (id, tenant_id, name)
        VALUES ('pod_7p2m', 'ten_silico', 'Reference Pod'), ('pod_8v6n', 'ten_silico', 'Second Pod')
      """)
    )
  seed_stage05(database)
  seed_rubrics(postgres, [(SILICO, "req_2c7hn5q8"), (CARBON_BANK, "req_7w3vk2r9")])
  return PostgresPanels(database, sink)


@pytest.fixture
def sources(database: Database) -> ApprovedPanelSources:
  return ApprovedPanelSources(PostgresApprovedShortlists(database))


@pytest.fixture
def source(panels: PostgresPanels, sources: ApprovedPanelSources) -> PanelSource:
  found = sources.get(SCOPE, SOURCE, 1, CANDIDATE)
  assert found is not None
  return found


@pytest.fixture
def new_panel(panels: PostgresPanels, source: PanelSource) -> Callable[[], CreatedPanel]:
  def create() -> CreatedPanel:
    created = panels.create(SCOPE, OWNER, source, LABELS, timedelta(hours=72), key())
    assert isinstance(created, CreatedPanel)
    return created

  return create


def reviewer(created: CreatedPanel, index: int) -> AssignmentScope:
  return AssignmentScope(SILICO, created.assignments[index].id)


def rate(panels: PostgresPanels, scope: AssignmentScope, value: int = 4) -> Ratings:
  opened = panels.open(scope)
  assert isinstance(opened, GuestPanel)
  return ratings_for(
    opened.rubric,
    {
      c.key: Rating(value, Reason(f"{c.label}: seen in the case study"))
      for c in opened.rubric.criteria
    },
  )


def submit(panels: PostgresPanels, scope: AssignmentScope, value: int = 4) -> Submitted:
  submitted = panels.submit(scope, 1, rate(panels, scope, value))
  assert isinstance(submitted, Submitted)
  return submitted


def visible_rows(database: Database, scope: AssignmentScope | RecruiterScope) -> dict[str, int]:
  with database.transaction(scope) as connection:
    return {
      table: connection.execute(text(f"SELECT count(*) FROM scorecard_{table}")).scalar_one()
      for table in ("assignments", "submissions", "ratings")
    }


def test_a_reviewer_sees_the_redacted_pages_and_the_rubric_but_no_peer_scorecard(
  panels: PostgresPanels,
  database: Database,
  source: PanelSource,
  new_panel: Callable[[], CreatedPanel],
) -> None:
  created = new_panel()
  submit(panels, reviewer(created, 0))

  opened = panels.open(reviewer(created, 1))

  assert isinstance(opened, GuestPanel)
  assert (opened.reviewer_label, opened.candidate_label) == ("Reviewer B", source.candidate_label)
  assert opened.pages == source.pages
  assert [c.key for c in opened.rubric.criteria] == ["reconciliation", "queues", "findings"]
  assert (opened.scorecard, opened.can_submit) == (None, True)
  assert visible_rows(database, reviewer(created, 1)) == {
    "assignments": 1,
    "submissions": 0,
    "ratings": 0,
  }


def test_a_recruiter_reads_no_rating_until_the_last_scorecard_reveals_the_panel(
  panels: PostgresPanels, database: Database, new_panel: Callable[[], CreatedPanel]
) -> None:
  created = new_panel()
  first = submit(panels, reviewer(created, 0), 4)

  collecting = panels.view(SCOPE, OWNER, created.panel)
  assert first.reveal is None
  assert collecting is not None and collecting.revealed is None
  assert [a.submitted_at is not None for a in collecting.assignments] == [True, False]
  assert visible_rows(database, SCOPE) == {"assignments": 2, "submissions": 1, "ratings": 0}

  last = submit(panels, reviewer(created, 1), 2)

  assert last.reveal == Reveal(last.scorecard.submitted_at, RevealCause.all_submitted)
  revealed = panels.view(SCOPE, OWNER, created.panel)
  assert revealed is not None and isinstance(revealed.revealed, Revealed)
  assert set(revealed.revealed.scorecards) == {first.scorecard, last.scorecard}
  assert revealed.did_not_submit == ()
  assert visible_rows(database, SCOPE)["ratings"] == 6
  assert visible_rows(database, reviewer(created, 0))["ratings"] == 3


def test_only_the_owner_gets_the_revealed_scorecards(
  panels: PostgresPanels, new_panel: Callable[[], CreatedPanel]
) -> None:
  created = new_panel()
  submit(panels, reviewer(created, 0))
  reveal = panels.close(SCOPE, OWNER, created.panel)

  colleague = panels.view(SCOPE, COLLEAGUE, created.panel)
  [listed] = panels.list(SCOPE)
  owner = panels.view(SCOPE, OWNER, created.panel)

  assert colleague is not None and colleague.revealed == reveal
  assert listed.revealed == reveal
  assert owner is not None and isinstance(owner.revealed, Revealed) and owner.reveal == reveal
  assert [a.reviewer_label for a in colleague.did_not_submit] == ["Reviewer B"]


def test_sending_the_new_panel_form_twice_creates_one_panel(
  panels: PostgresPanels, source: PanelSource
) -> None:
  operation = key()
  first = panels.create(SCOPE, OWNER, source, LABELS, timedelta(hours=72), operation)
  again = panels.create(SCOPE, OWNER, source, LABELS[::-1], timedelta(hours=72), operation)
  changed = panels.create(SCOPE, OWNER, source, ("Reviewer C",), timedelta(hours=72), operation)
  colleagues = panels.create(SCOPE, COLLEAGUE, source, LABELS, timedelta(hours=72), operation)

  assert isinstance(first, CreatedPanel) and isinstance(again, CreatedPanel)
  assert again.panel == first.panel and set(again.assignments) == set(first.assignments)
  assert changed is CreateFailure.conflict
  assert isinstance(colleagues, CreatedPanel) and colleagues.panel != first.panel
  assert len(panels.list(SCOPE)) == 2


def test_closing_early_marks_the_rest_did_not_submit_and_refuses_their_scorecards(
  panels: PostgresPanels, new_panel: Callable[[], CreatedPanel]
) -> None:
  created = new_panel()
  first = submit(panels, reviewer(created, 0))
  late = rate(panels, reviewer(created, 1))

  assert panels.close(SCOPE, COLLEAGUE, created.panel) is CloseFailure.not_owner
  reveal = panels.close(SCOPE, OWNER, created.panel)

  assert isinstance(reveal, Reveal) and reveal.cause is RevealCause.closed
  view = panels.view(SCOPE, OWNER, created.panel)
  assert view is not None and isinstance(view.revealed, Revealed)
  assert view.revealed.scorecards == (first.scorecard,)
  assert [a.reviewer_label for a in view.did_not_submit] == ["Reviewer B"]
  assert panels.submit(reviewer(created, 1), 1, late) is SubmitFailure.closed
  opened = panels.open(reviewer(created, 1))
  assert isinstance(opened, GuestPanel) and not opened.can_submit
  assert panels.close(SCOPE, OWNER, created.panel) is CloseFailure.revealed


def test_row_level_security_refuses_a_scorecard_on_a_closed_panel_or_an_expired_grant(
  panels: PostgresPanels,
  database: Database,
  postgres: Postgres,
  new_panel: Callable[[], CreatedPanel],
) -> None:
  closed, expired = new_panel(), new_panel()
  assert isinstance(panels.close(SCOPE, OWNER, closed.panel), Reveal)
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      text("""
        UPDATE scorecard_assignments
        SET issued_at = issued_at - interval '80 hours',
          expires_at = expires_at - interval '80 hours'
        WHERE panel_id = :panel
      """),
      {"panel": expired.panel.value},
    )

  assert panels.open(reviewer(expired, 0)) is OpenFailure.expired
  assert panels.submit(reviewer(expired, 0), 1, ()) is SubmitFailure.expired
  for created in (closed, expired):
    with (
      pytest.raises(ProgrammingError, match="row-level security"),
      database.transaction(reviewer(created, 0)) as connection,
    ):
      connection.execute(
        text("""
          INSERT INTO scorecard_submissions
            (tenant_id, assignment_id, panel_id, rubric_id, rubric_revision, submitted_at)
          VALUES ('ten_silico', :assignment, :panel, 'rub_2c7hn5q8', 1, current_timestamp)
        """),
        {"assignment": created.assignments[0].id.value, "panel": created.panel.value},
      )


def test_an_exact_retry_returns_the_stored_scorecard_and_a_changed_one_conflicts(
  panels: PostgresPanels, new_panel: Callable[[], CreatedPanel]
) -> None:
  created = new_panel()
  scope = reviewer(created, 0)
  first = submit(panels, scope, 4)

  assert panels.submit(scope, 1, rate(panels, scope, 4)) == Submitted(first.scorecard, None)
  assert panels.submit(scope, 1, rate(panels, scope, 5)) is SubmitFailure.conflict
  stale = panels.submit(reviewer(created, 1), 2, rate(panels, reviewer(created, 1)))
  assert stale is SubmitFailure.conflict
  opened = panels.open(scope)
  assert isinstance(opened, GuestPanel) and opened.scorecard == first.scorecard


def test_only_the_owner_records_a_debrief_and_only_after_the_reveal(
  panels: PostgresPanels, new_panel: Callable[[], CreatedPanel]
) -> None:
  created = new_panel()
  reason = Reason("Strong reconciliation, the queue answer needs a follow-up.")

  def record(actor: ActorId, panel: PanelId = created.panel) -> Debrief | DebriefFailure:
    return panels.record_debrief(SCOPE, actor, panel, Decision.hire, reason, None)

  assert record(OWNER) is DebriefFailure.not_revealed
  assert isinstance(panels.close(SCOPE, OWNER, created.panel), Reveal)
  assert record(COLLEAGUE) is DebriefFailure.not_owner
  assert record(OWNER, PanelId("pan_missing")) is DebriefFailure.unavailable
  debrief = record(OWNER)
  assert isinstance(debrief, Debrief)
  assert (debrief.decision, debrief.reason, debrief.actor) == (Decision.hire, reason, OWNER)


def test_row_level_security_refuses_a_debrief_by_anyone_but_the_owner(
  panels: PostgresPanels, database: Database, new_panel: Callable[[], CreatedPanel]
) -> None:
  created = new_panel()
  assert isinstance(panels.close(SCOPE, OWNER, created.panel), Reveal)

  with (
    pytest.raises(ProgrammingError, match="row-level security"),
    database.transaction(SCOPE) as connection,
  ):
    connection.execute(
      text("""
        INSERT INTO scorecard_debriefs
          (tenant_id, id, panel_id, decision, reason, actor_id, recorded_at)
        VALUES ('ten_silico', 'dbf_colleague', :panel, 'hire', 'Looks strong', :actor,
          current_timestamp)
      """),
      {"panel": created.panel.value, "actor": COLLEAGUE.value},
    )


def test_a_correction_supersedes_the_current_debrief_and_both_stay(
  panels: PostgresPanels, new_panel: Callable[[], CreatedPanel]
) -> None:
  created = new_panel()
  assert isinstance(panels.close(SCOPE, OWNER, created.panel), Reveal)

  def record(decision: Decision, supersedes: DebriefId | None) -> Debrief | DebriefFailure:
    reason = Reason(f"Decided {decision}")
    return panels.record_debrief(SCOPE, OWNER, created.panel, decision, reason, supersedes)

  first = record(Decision.hire, None)
  assert isinstance(first, Debrief)
  assert record(Decision.no_hire, None) is DebriefFailure.conflict
  correction = record(Decision.no_hire, first.id)
  assert isinstance(correction, Debrief) and correction.supersedes == first.id
  assert record(Decision.hire, first.id) is DebriefFailure.conflict

  view = panels.view(SCOPE, OWNER, created.panel)
  assert view is not None and isinstance(view.revealed, Revealed)
  assert view.revealed.debriefs == (first, correction)
  assert view.revealed.current_debrief == correction


def emitted(sink: MemorySink) -> list[tuple[str, str | None, dict[str, Any]]]:
  """Each event so far as its name, trigger and JSON properties, oldest first; then clears."""
  events = [
    (
      event.event_name,
      event.ui_trigger.value if event.ui_trigger else None,
      cast(dict[str, Any], event_json(event)["properties"]),
    )
    for event in sink.events
  ]
  sink.events.clear()
  return events


def test_a_panel_emits_each_step_once_after_it_commits_with_no_label_or_reason(
  panels: PostgresPanels, source: PanelSource, sink: MemorySink
) -> None:
  operation = key()
  created = panels.create(SCOPE, OWNER, source, LABELS, timedelta(hours=72), operation)
  assert isinstance(created, CreatedPanel)
  assert panels.create(SCOPE, OWNER, source, LABELS, timedelta(hours=72), operation) == created
  ((name, trigger, properties),) = emitted(sink)
  assert (name, trigger) == ("scorecards.panel_created", "create_panel")
  assert properties["panel"] == created.panel.value
  assert properties["assigned_count"] == 2
  assert properties["confidentiality_tier"] == int(source.tier)

  submit(panels, reviewer(created, 0))
  retry = rate(panels, reviewer(created, 0))
  assert isinstance(panels.submit(reviewer(created, 0), 1, retry), Submitted)
  ((name, trigger, properties),) = emitted(sink)
  assert (name, trigger) == ("scorecards.scorecard_submitted", "submit_scorecard")
  assert properties["assignment"] == created.assignments[0].id.value
  assert isinstance(properties["duration_sec"], float)

  submit(panels, reviewer(created, 1))
  (_, (name, trigger, properties)) = emitted(sink)
  assert (name, trigger) == ("scorecards.panel_revealed", "submit_scorecard")
  assert properties["cause"] == "all_submitted"
  assert (properties["submitted_count"], properties["did_not_submit_count"]) == (2, 0)
  assert isinstance(properties["duration_sec"], float) and properties["duration_sec"] >= 0

  reason = Reason("Reviewer A liked the reconciliation answer.")
  first_debrief = panels.record_debrief(SCOPE, OWNER, created.panel, Decision.hire, reason, None)
  assert isinstance(first_debrief, Debrief)
  correction = panels.record_debrief(
    SCOPE, OWNER, created.panel, Decision.no_hire, reason, first_debrief.id
  )
  assert isinstance(correction, Debrief)
  debriefs = emitted(sink)
  assert [(name, trigger) for name, trigger, _ in debriefs] == [
    ("scorecards.debrief_recorded", "record_debrief")
  ] * 2
  assert [(p["decision"], p["supersedes"]) for _, _, p in debriefs] == [
    ("hire", False),
    ("no_hire", True),
  ]
  assert all(
    text not in repr(properties) for _, _, properties in debriefs for text in (*LABELS, reason.text)
  )


def test_closing_early_emits_the_reveal_with_who_did_not_submit(
  panels: PostgresPanels, new_panel: Callable[[], CreatedPanel], sink: MemorySink
) -> None:
  created = new_panel()
  submit(panels, reviewer(created, 0))
  emitted(sink)

  assert isinstance(panels.close(SCOPE, OWNER, created.panel), Reveal)
  assert panels.close(SCOPE, OWNER, created.panel) is CloseFailure.revealed
  assert panels.submit(reviewer(created, 1), 1, rate(panels, reviewer(created, 1))) is (
    SubmitFailure.closed
  )

  ((name, trigger, properties),) = emitted(sink)
  assert (name, trigger) == ("scorecards.panel_revealed", "close_panel")
  assert properties["cause"] == "closed"
  assert (properties["submitted_count"], properties["did_not_submit_count"]) == (1, 1)


def race[T](calls: list[Callable[[], T]]) -> list[T]:
  """Run every call at once, released together by a barrier."""
  barrier = threading.Barrier(len(calls))
  results: list[T | None] = [None] * len(calls)

  def run(index: int) -> None:
    barrier.wait()
    results[index] = calls[index]()

  threads = [threading.Thread(target=run, args=(index,)) for index in range(len(calls))]
  for thread in threads:
    thread.start()
  for thread in threads:
    thread.join()
  return [result for result in results if result is not None]


def test_two_concurrent_final_scorecards_reveal_the_panel_exactly_once(
  panels: PostgresPanels, new_panel: Callable[[], CreatedPanel], sink: MemorySink
) -> None:
  for _ in range(8):
    created = new_panel()
    calls = [
      partial(panels.submit, reviewer(created, index), 1, rate(panels, reviewer(created, index)))
      for index in range(2)
    ]

    results = race(calls)

    assert all(isinstance(result, Submitted) for result in results)
    reveals = [r.reveal for r in results if isinstance(r, Submitted) and r.reveal is not None]
    assert len(reveals) == 1
    names = [name for name, _, _ in emitted(sink)]
    assert names.count("scorecards.panel_revealed") == 1


def test_a_close_racing_the_last_scorecard_reveals_the_panel_exactly_once(
  panels: PostgresPanels, new_panel: Callable[[], CreatedPanel]
) -> None:
  for _ in range(8):
    created = new_panel()
    submit(panels, reviewer(created, 0))
    last = rate(panels, reviewer(created, 1))

    closed, submitted = race(
      [
        partial(panels.close, SCOPE, OWNER, created.panel),
        partial(panels.submit, reviewer(created, 1), 1, last),
      ]
    )

    close_revealed = isinstance(closed, Reveal)
    submit_revealed = isinstance(submitted, Submitted) and submitted.reveal is not None
    assert close_revealed != submit_revealed
    assert closed is CloseFailure.revealed or submitted is SubmitFailure.closed


def test_a_panels_assignments_are_fixed_when_it_is_created(
  panels: PostgresPanels, database: Database, new_panel: Callable[[], CreatedPanel]
) -> None:
  created = new_panel()

  with (
    pytest.raises(ProgrammingError, match="row-level security"),
    database.transaction(SCOPE) as connection,
  ):
    connection.execute(
      text("""
        INSERT INTO scorecard_assignments
          (tenant_id, id, panel_id, reviewer_label, issued_at, expires_at)
        VALUES ('ten_silico', 'asg_late', :panel, 'Reviewer C', current_timestamp,
          current_timestamp + interval '1 hour')
      """),
      {"panel": created.panel.value},
    )


def test_panels_in_another_tenant_pod_or_above_clearance_are_invisible(
  panels: PostgresPanels, sources: ApprovedPanelSources, new_panel: Callable[[], CreatedPanel]
) -> None:
  silico = new_panel()
  carbon_source = sources.get(
    CARBON_SCOPE, SourceShortlistId("ssl_5d8mr3h7"), 1, CandidateId("cand_6j8pz5m4")
  )
  assert carbon_source is not None and carbon_source.tier is ConfidentialityTier.restricted
  carbon = panels.create(
    CARBON_SCOPE, CARBON_OWNER, carbon_source, ("Risk committee",), timedelta(hours=1), key()
  )
  assert isinstance(carbon, CreatedPanel)
  standard_carbon = RecruiterScope(CARBON_BANK, frozenset(), ConfidentialityTier.standard)

  assert panels.view(ACTORS["SI_RECRUITER_OTHER_POD"].scope, COLLEAGUE, silico.panel) is None
  assert panels.view(CARBON_SCOPE, CARBON_OWNER, silico.panel) is None
  assert [view.id for view in panels.list(CARBON_SCOPE)] == [carbon.panel]
  assert panels.view(standard_carbon, CARBON_OWNER, carbon.panel) is None
  assert panels.list(standard_carbon) == ()
  assert (
    panels.open(AssignmentScope(CARBON_BANK, silico.assignments[0].id)) is OpenFailure.unavailable
  )


def test_a_panel_takes_the_requisitions_current_rubric_or_none(
  panels: PostgresPanels, postgres: Postgres, sources: ApprovedPanelSources, source: PanelSource
) -> None:
  seed_rubrics(postgres, [(SILICO, "req_2c7hn5q8")], revision=2)
  other_scope = ACTORS["SI_RECRUITER_OTHER_POD"].scope
  [other_pod] = sources.candidates(other_scope)

  current = panels.rubric(SCOPE, source.requisition_id)
  created = panels.create(SCOPE, OWNER, source, LABELS, timedelta(hours=1), key())

  assert current is not None and current.revision == 2
  assert isinstance(created, CreatedPanel)
  view = panels.view(SCOPE, OWNER, created.panel)
  assert view is not None and view.rubric == current
  no_rubric = panels.create(
    other_scope, ActorId("act_9k2mz7r6"), other_pod, LABELS, timedelta(hours=1), key()
  )
  assert no_rubric is CreateFailure.no_rubric


def test_panel_sources_list_only_guest_redacted_pages_the_recruiter_may_see(
  panels: PostgresPanels, sources: ApprovedPanelSources, database: Database
) -> None:
  listed = sources.candidates(SCOPE)
  approved = PostgresApprovedShortlists(database).list_available(SCOPE)

  assert {(s.source_shortlist_id.value, s.candidate_id.value) for s in listed} == {
    ("ssl_7f2pk4x8", "cand_9v3bn8h6"),
    ("ssl_6b3zr7j2", "cand_8n9xr7b2"),
    ("ssl_9q4pn2s5", "cand_5g8pb4z2"),
  }
  assert {s.pages for s in listed} == {
    tuple(PanelPage(p.page_number, p.text) for p in c.pages) for a in approved for c in a.candidates
  }
  every_page = " ".join(page.text for s in listed for page in s.pages)
  assert not any(part in every_page for part in BILINGUAL_NAME_PARTS)
  denied = {
    "another pod's revision": ("ssl_3v6nb2w9", "cand_4c8gv2d6"),
    "a withdrawn revision": ("ssl_8q2vt7m4", "cand_7k4vs6n8"),
    "a Candidate not on the revision": (SOURCE.value, "cand_8n9xr7b2"),
  }
  found = {
    case: sources.get(SCOPE, SourceShortlistId(source), 1, CandidateId(candidate))
    for case, (source, candidate) in denied.items()
  }
  assert found == dict.fromkeys(denied)


def test_the_tables_module_matches_the_migrated_schema(postgres: Postgres) -> None:
  with postgres.bypassing_rls() as superuser:
    inspector = sqlalchemy.inspect(superuser)
    migrated = {
      table: {c["name"] for c in inspector.get_columns(table)} for table in metadata.tables
    }

  assert migrated == {table.name: set(table.columns.keys()) for table in metadata.tables.values()}
