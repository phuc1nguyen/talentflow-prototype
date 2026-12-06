"""The joint handoff removes raw fixture values before constructing a sharing DTO."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, ProgrammingError
from support import Postgres

from talentflow.adapters.postgres import Database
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
from talentflow.core.sharing.projection import ApprovedShortlist
from talentflow.core.tenancy import (
  ConfidentialityTier,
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
