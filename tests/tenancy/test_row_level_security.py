"""What row-level security guarantees a module owner, proved as the app role.

The stand-in tables play Candidates (see `stand_in.py`). Fixtures: Silico with pods `pod_alpha`
and `pod_beta`; Candidates at tiers 1, 2 and 3; `cand_locked_beta` (tier 1) and
`cand_locked_exec` (tier 3) locked by `pod_beta`; one Carbon Bank Candidate; one note by
`pod_beta`.
"""

from datetime import UTC, datetime

import pytest
import sqlalchemy
from sqlalchemy import Connection, insert, select, update
from sqlalchemy.exc import ProgrammingError
from stand_in import STAND_IN_SQL
from support import ALPHA, BETA, CARBON_BANK, SILICO, SILICO_PODS, Postgres, recruiter

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.tenancy.tables import client_pods, exclusivity_locks, tenants
from talentflow.core.tenancy import (
  ClientPodId,
  ConfidentialityTier,
  Scope,
  ShortlistId,
  ShortlistScope,
)

REACHABLE = """
  FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
  WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
    AND c.relkind IN ('r', 'p', 'v', 'm')
    AND has_table_privilege('talentflow_app', c.oid, 'SELECT, INSERT, UPDATE, DELETE')
"""
REACHABLE_RELATIONS = sqlalchemy.text(f"SELECT format('%I.%I', n.nspname, c.relname) {REACHABLE}")
UNPROTECTED = sqlalchemy.text(f"""
  SELECT c.relname {REACHABLE}
    AND CASE c.relkind
      WHEN 'v' THEN NOT coalesce('security_invoker=true' = ANY (c.reloptions), false)
      WHEN 'm' THEN true
      ELSE NOT (c.relrowsecurity AND c.relforcerowsecurity)
    END
""")
POLICY_REFUSED = "violates row-level security policy"
FIRST_LOCK = datetime(2026, 12, 1, tzinfo=UTC)
SECOND_LOCK = datetime(2026, 12, 2, tzinfo=UTC)
CLEARANCE_2 = ConfidentialityTier.restricted
READS = {
  "candidates": "SELECT id FROM stand_in_candidates",
  "details": "SELECT candidate_id FROM stand_in_candidate_details",
  "directory": "SELECT id FROM stand_in_candidate_directory",
  "notes": "SELECT body FROM stand_in_notes",
}
CANDIDATES = [
  ("cand_open", SILICO.value, 1, ["python"], "senior"),
  ("cand_restricted", SILICO.value, 2, ["go"], "mid"),
  ("cand_exec", SILICO.value, 3, ["finance"], "exec"),
  ("cand_locked_beta", SILICO.value, 1, ["rust"], "senior"),
  ("cand_locked_exec", SILICO.value, 3, ["risk"], "exec"),
  ("cand_carbon", CARBON_BANK.value, 1, ["sql"], "junior"),
]
SILICO_CANDIDATES = {row[0] for row in CANDIDATES if row[1] == SILICO.value}


def read(database: Database, scope: Scope, relation: str) -> set[str]:
  with database.transaction(scope) as connection:
    return set(connection.execute(sqlalchemy.text(READS[relation])).scalars())


def directory(database: Database, scope: Scope) -> dict[str, tuple[bool, datetime | None]]:
  with database.transaction(scope) as connection:
    rows = connection.execute(
      sqlalchemy.text("SELECT id, locked, locked_at FROM stand_in_candidate_directory")
    )
    return {row.id: (row.locked, row.locked_at) for row in rows}


def tier(postgres: Postgres, candidate: str) -> int:
  with postgres.superuser() as superuser:
    return superuser.execute(
      sqlalchemy.text("SELECT tier FROM stand_in_candidates WHERE id = :id"), {"id": candidate}
    ).scalar_one()


def unprotected(connection: Connection) -> set[str]:
  return set(connection.execute(UNPROTECTED).scalars())


@pytest.fixture
def stand_ins(postgres: Postgres) -> Postgres:
  with postgres.owner() as owner:
    owner.execute(sqlalchemy.text(STAND_IN_SQL))
  with postgres.superuser() as superuser:
    superuser.execute(insert(client_pods), SILICO_PODS)
    for row in CANDIDATES:
      superuser.execute(
        sqlalchemy.text(
          "INSERT INTO stand_in_candidates (id, tenant_id, tier, skills, seniority)"
          " VALUES (:id, :tenant_id, :tier, :skills, :seniority)"
        ),
        dict(zip(("id", "tenant_id", "tier", "skills", "seniority"), row, strict=True)),
      )
    superuser.execute(
      sqlalchemy.text(
        "INSERT INTO stand_in_candidate_details (candidate_id, tenant_id, name, email)"
        " SELECT id, tenant_id, 'Synthetic ' || id, id || '@example.test'"
        " FROM stand_in_candidates"
      )
    )
    superuser.execute(
      insert(exclusivity_locks),
      [
        {
          "tenant_id": SILICO.value,
          "candidate_id": "cand_locked_beta",
          "client_pod_id": BETA.value,
          "taken_at": FIRST_LOCK,
        },
        {
          "tenant_id": SILICO.value,
          "candidate_id": "cand_locked_exec",
          "client_pod_id": BETA.value,
          "taken_at": SECOND_LOCK,
        },
      ],
    )
    superuser.execute(
      sqlalchemy.text(
        "INSERT INTO stand_in_notes (tenant_id, candidate_id, client_pod_id, body)"
        " VALUES ('ten_silico', 'cand_open', 'pod_beta', 'beta note')"
      )
    )
  return postgres


def test_a_connection_without_context_sees_nothing(stand_ins: Postgres) -> None:
  with stand_ins.app() as connection:
    relations = set(connection.execute(REACHABLE_RELATIONS).scalars())
    counts = {
      relation: connection.execute(sqlalchemy.text(f"SELECT count(*) FROM {relation}")).scalar_one()
      for relation in relations
    }

  assert {"public.tenants", "public.stand_in_candidate_directory"} <= relations
  assert set(counts.values()) == {0}


def test_a_recruiter_never_sees_another_tenants_rows(
  stand_ins: Postgres, database: Database
) -> None:
  silico = recruiter(ALPHA, BETA)
  carbon_bank = recruiter(tenant=CARBON_BANK)

  assert read(database, silico, "candidates") == SILICO_CANDIDATES
  assert read(database, silico, "details") == SILICO_CANDIDATES
  assert read(database, carbon_bank, "candidates") == {"cand_carbon"}
  assert read(database, carbon_bank, "directory") == {"cand_carbon"}
  with database.transaction(carbon_bank) as connection:
    assert set(connection.execute(select(tenants.c.id)).scalars()) == {CARBON_BANK.value}
    assert list(connection.execute(select(client_pods.c.id))) == []
    assert list(connection.execute(select(exclusivity_locks.c.candidate_id))) == []


def test_another_tenants_pods_in_a_scope_grant_nothing(
  stand_ins: Postgres, database: Database
) -> None:
  scope = recruiter(ALPHA, BETA, tenant=CARBON_BANK)

  with database.transaction(scope) as connection:
    assert list(connection.execute(select(client_pods.c.id))) == []
    assert list(connection.execute(select(exclusivity_locks.c.candidate_id))) == []
  assert read(database, scope, "notes") == set()
  assert directory(database, scope) == {"cand_carbon": (False, None)}


def test_a_candidate_above_clearance_is_hidden_everywhere(
  stand_ins: Postgres, database: Database
) -> None:
  scope = recruiter(ALPHA, BETA, clearance=CLEARANCE_2)
  within = {"cand_open", "cand_restricted", "cand_locked_beta"}

  assert read(database, scope, "candidates") == within
  assert read(database, scope, "details") == within
  assert read(database, scope, "directory") == within


def test_another_pods_lock_hides_details_and_marks_the_directory_row(
  stand_ins: Postgres, database: Database
) -> None:
  scope = recruiter(ALPHA)

  entries = directory(database, scope)

  assert entries["cand_locked_beta"] == (True, FIRST_LOCK)
  assert entries["cand_locked_exec"] == (True, SECOND_LOCK)
  assert entries["cand_open"] == (False, None)
  assert read(database, scope, "details") == SILICO_CANDIDATES - {
    "cand_locked_beta",
    "cand_locked_exec",
  }


@pytest.mark.parametrize("pods", [(BETA,), (ALPHA, BETA)], ids=["holding_pod", "both_pods"])
def test_the_pod_holding_the_lock_reads_the_full_record(
  stand_ins: Postgres, database: Database, pods: tuple[ClientPodId, ...]
) -> None:
  scope = recruiter(*pods)

  assert read(database, scope, "details") == SILICO_CANDIDATES
  assert directory(database, scope)["cand_locked_beta"] == (False, None)


def test_a_released_lock_hides_nothing(stand_ins: Postgres, database: Database) -> None:
  with stand_ins.superuser() as superuser:
    superuser.execute(
      update(exclusivity_locks)
      .where(exclusivity_locks.c.candidate_id == "cand_locked_beta")
      .values(released_at=datetime(2026, 12, 3, tzinfo=UTC))
    )
  scope = recruiter(ALPHA)

  assert "cand_locked_beta" in read(database, scope, "details")
  assert directory(database, scope)["cand_locked_beta"] == (False, None)


def test_a_recruiter_without_pods_treats_every_lock_as_another_pods(
  stand_ins: Postgres, database: Database
) -> None:
  scope = recruiter()

  entries = directory(database, scope)

  assert entries["cand_locked_beta"] == (True, FIRST_LOCK)
  assert entries["cand_locked_exec"] == (True, SECOND_LOCK)
  assert {"cand_locked_beta", "cand_locked_exec"}.isdisjoint(read(database, scope, "details"))


def test_another_pods_lock_row_is_never_readable(stand_ins: Postgres, database: Database) -> None:
  locks = select(exclusivity_locks.c.candidate_id)
  with database.transaction(recruiter(ALPHA)) as connection:
    alpha = set(connection.execute(locks).scalars())
  with database.transaction(recruiter(BETA)) as connection:
    beta = set(connection.execute(locks).scalars())

  assert alpha == set()
  assert beta == {"cand_locked_beta", "cand_locked_exec"}


def test_a_pods_notes_stay_inside_the_pod(stand_ins: Postgres, database: Database) -> None:
  assert read(database, recruiter(BETA), "notes") == {"beta note"}
  assert read(database, recruiter(ALPHA), "notes") == set()
  assert read(database, recruiter(), "notes") == set()


def test_a_recruiter_sees_only_their_own_pods(stand_ins: Postgres, database: Database) -> None:
  with database.transaction(recruiter(ALPHA)) as connection:
    pods = set(connection.execute(select(client_pods.c.id)).scalars())

  assert pods == {ALPHA.value}


def test_a_reviewer_reads_no_candidate(stand_ins: Postgres, database: Database) -> None:
  scope = ShortlistScope(tenant=SILICO, shortlist=ShortlistId("shl_demo"))

  with database.transaction(scope) as connection:
    assert set(connection.execute(select(tenants.c.id)).scalars()) == {SILICO.value}
  assert {relation: read(database, scope, relation) for relation in READS} == {
    relation: set() for relation in READS
  }


@pytest.mark.parametrize(
  ("setting", "clearance", "visible"),
  [("2", 2, 3), ("", None, 0), ("0", None, 0), ("4", None, 0), ("12", None, 0), ("two", None, 0)],
)
def test_a_malformed_clearance_reads_as_none(
  stand_ins: Postgres, setting: str, clearance: int | None, visible: int
) -> None:
  with stand_ins.app() as connection:
    connection.execute(
      sqlalchemy.text(
        "SELECT set_config('app.tenant_id', 'ten_silico', false),"
        " set_config('app.clearance', :clearance, false)"
      ),
      {"clearance": setting},
    )
    row = connection.execute(
      sqlalchemy.text("SELECT app.clearance(), (SELECT count(*) FROM stand_in_candidates)")
    ).one()

  assert tuple(row) == (clearance, visible)


def test_a_recruiter_raises_a_tier_up_to_their_clearance(
  stand_ins: Postgres, database: Database
) -> None:
  with database.transaction(recruiter(ALPHA, clearance=CLEARANCE_2)) as connection:
    changed = connection.execute(
      sqlalchemy.text("UPDATE stand_in_candidates SET tier = 2 WHERE id = 'cand_open'")
    ).rowcount

  assert changed == 1
  assert tier(stand_ins, "cand_open") == 2


def test_raising_a_tier_above_ones_clearance_is_refused(
  stand_ins: Postgres, database: Database
) -> None:
  with (
    pytest.raises(ProgrammingError, match=POLICY_REFUSED),
    database.transaction(recruiter(ALPHA, clearance=CLEARANCE_2)) as connection,
  ):
    connection.execute(
      sqlalchemy.text("UPDATE stand_in_candidates SET tier = 3 WHERE id = 'cand_open'")
    )

  assert tier(stand_ins, "cand_open") == 1


def test_lowering_a_tier_needs_clearance_at_or_above_it(
  stand_ins: Postgres, database: Database
) -> None:
  lower = sqlalchemy.text("UPDATE stand_in_candidates SET tier = 1 WHERE id = 'cand_exec'")
  with database.transaction(recruiter(ALPHA, clearance=CLEARANCE_2)) as connection:
    below = connection.execute(lower).rowcount
  assert (below, tier(stand_ins, "cand_exec")) == (0, 3)

  with database.transaction(recruiter(ALPHA)) as connection:
    at = connection.execute(lower).rowcount
  assert (at, tier(stand_ins, "cand_exec")) == (1, 1)


def test_a_candidate_another_pod_locked_cannot_be_written(
  stand_ins: Postgres, database: Database
) -> None:
  candidate = sqlalchemy.text(
    "UPDATE stand_in_candidates SET seniority = 'lead' WHERE id = 'cand_locked_beta'"
  )
  details = sqlalchemy.text(
    "UPDATE stand_in_candidate_details SET name = 'Renamed' WHERE candidate_id = 'cand_locked_beta'"
  )
  with database.transaction(recruiter(ALPHA)) as connection:
    alpha = (connection.execute(candidate).rowcount, connection.execute(details).rowcount)
  with database.transaction(recruiter(BETA)) as connection:
    beta = (connection.execute(candidate).rowcount, connection.execute(details).rowcount)

  assert (alpha, beta) == ((0, 0), (1, 1))


@pytest.mark.parametrize(
  ("tenant", "candidate_tier"),
  [(SILICO.value, 2), (CARBON_BANK.value, 1)],
  ids=["above_clearance", "other_tenant"],
)
def test_adding_a_candidate_outside_ones_reach_is_refused(
  stand_ins: Postgres, database: Database, tenant: str, candidate_tier: int
) -> None:
  add = sqlalchemy.text(
    "INSERT INTO stand_in_candidates (id, tenant_id, tier, skills, seniority)"
    " VALUES (:id, :tenant_id, :tier, '{java}', 'mid')"
  )
  scope = recruiter(ALPHA, clearance=ConfidentialityTier.standard)
  with database.transaction(scope) as connection:
    connection.execute(add, {"id": "cand_new", "tenant_id": SILICO.value, "tier": 1})

  with (
    pytest.raises(ProgrammingError, match=POLICY_REFUSED),
    database.transaction(scope) as connection,
  ):
    connection.execute(add, {"id": "cand_refused", "tenant_id": tenant, "tier": candidate_tier})


def test_details_are_added_only_within_clearance(stand_ins: Postgres, database: Database) -> None:
  with stand_ins.superuser() as superuser:
    superuser.execute(
      sqlalchemy.text(
        "INSERT INTO stand_in_candidates (id, tenant_id, tier, skills, seniority)"
        " VALUES ('cand_bare', 'ten_silico', 2, '{java}', 'mid')"
      )
    )
  add = sqlalchemy.text(
    "INSERT INTO stand_in_candidate_details (candidate_id, tenant_id, name, email)"
    " VALUES ('cand_bare', 'ten_silico', 'Synthetic Bare', 'bare@example.test')"
  )

  with (
    pytest.raises(ProgrammingError, match=POLICY_REFUSED),
    database.transaction(recruiter(ALPHA, clearance=ConfidentialityTier.standard)) as connection,
  ):
    connection.execute(add)
  with database.transaction(recruiter(ALPHA, clearance=CLEARANCE_2)) as connection:
    connection.execute(add)

  assert "cand_bare" in read(database, recruiter(ALPHA, clearance=CLEARANCE_2), "details")


@pytest.mark.parametrize(
  "statement",
  [
    "INSERT INTO tenants (id, name, kind) VALUES ('ten_new', 'New', 'standalone')",
    "UPDATE tenants SET name = 'Renamed'",
    "DELETE FROM client_pods",
    "INSERT INTO exclusivity_locks (tenant_id, candidate_id, client_pod_id)"
    " VALUES ('ten_silico', 'cand_open', 'pod_alpha')",
    "CREATE TABLE owned_by_the_app (id int)",
  ],
)
def test_the_app_role_writes_nothing_in_the_tenancy_tables(
  database: Database, statement: str
) -> None:
  with (
    pytest.raises(ProgrammingError, match="permission denied"),
    database.transaction(recruiter(ALPHA)) as connection,
  ):
    connection.execute(sqlalchemy.text(statement))


def test_every_relation_the_app_can_reach_forces_row_level_security(stand_ins: Postgres) -> None:
  """Each table has ENABLE and FORCE, each view is security_invoker. Every later migration is
  held to this with no new test."""
  with stand_ins.superuser() as superuser:
    reachable = set(superuser.execute(REACHABLE_RELATIONS).scalars())
    assert unprotected(superuser) == set()

  assert "public.stand_in_candidate_details" in reachable


def test_the_protection_check_names_a_table_without_force_and_a_definer_view(
  postgres: Postgres,
) -> None:
  with postgres.owner() as owner:
    owner.execute(
      sqlalchemy.text("""
        CREATE TABLE enabled_not_forced (id int);
        ALTER TABLE enabled_not_forced ENABLE ROW LEVEL SECURITY;
        CREATE VIEW runs_as_owner AS SELECT id FROM tenants;
        GRANT SELECT ON enabled_not_forced, runs_as_owner TO talentflow_app;
      """)
    )
    assert unprotected(owner) == {"enabled_not_forced", "runs_as_owner"}
