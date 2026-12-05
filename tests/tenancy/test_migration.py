"""The first migration runs as a non-superuser owner, on any database of a cluster that already
has its roles, and undoes itself."""

import uuid

import pytest
import sqlalchemy
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from support import APP_LOGIN, OWNER, Cluster, Postgres, autocommit, downgrade, migrate, recruiter

from talentflow.adapters.postgres import Database
from talentflow.core.tenancy import TenantId


def tenant_ids(connection: Connection) -> set[str]:
  return set(connection.execute(sqlalchemy.text("SELECT id FROM tenants")).scalars())


def test_the_migrator_is_not_a_superuser(postgres: Postgres) -> None:
  with postgres.superuser() as superuser:
    role = superuser.execute(
      sqlalchemy.text(
        "SELECT rolsuper, rolbypassrls, rolcreaterole FROM pg_roles WHERE rolname = :role"
      ),
      {"role": OWNER},
    ).one()

  assert tuple(role) == (False, False, True)


def test_a_second_database_in_the_same_cluster_migrates(cluster: Cluster) -> None:
  name = f"second_{uuid.uuid4().hex}"
  cluster.create_database(name)

  migrate(cluster.url(name, login=OWNER))

  database = Database(cluster.url(name, login=APP_LOGIN))
  try:
    with database.transaction(recruiter()) as connection:
      assert tenant_ids(connection) == {"ten_silico"}
  finally:
    database.dispose()


def test_downgrade_then_upgrade_returns_to_head(postgres: Postgres) -> None:
  downgrade(postgres.owner_url)

  with postgres.superuser() as superuser:
    gone = superuser.execute(
      sqlalchemy.text("SELECT to_regclass('public.tenants'), to_regnamespace('app')")
    ).one()
    roles = superuser.execute(
      sqlalchemy.text(
        "SELECT count(*) FROM pg_roles"
        " WHERE rolname IN ('talentflow_app', 'talentflow_lock_reader')"
      )
    ).scalar_one()
  assert tuple(gone) == (None, None)
  assert roles == 2

  migrate(postgres.owner_url)

  with postgres.superuser() as superuser:
    assert tenant_ids(superuser) == {"ten_carbon_bank", "ten_silico"}


def test_both_tenants_are_seeded_with_ids_a_ref_accepts(postgres: Postgres) -> None:
  with postgres.superuser() as superuser:
    tenants = superuser.execute(sqlalchemy.text("SELECT id, kind FROM tenants ORDER BY id")).all()

  assert [tuple(row) for row in tenants] == [
    ("ten_carbon_bank", "integrated"),
    ("ten_silico", "standalone"),
  ]
  assert [TenantId(row.id).ref.value for row in tenants] == ["ten_carbon_bank", "ten_silico"]


@pytest.mark.parametrize(
  "statement",
  [
    "INSERT INTO client_pods (id, tenant_id, name) VALUES ('ten_x', 'ten_silico', 'X')",
    "INSERT INTO exclusivity_locks (tenant_id, candidate_id, client_pod_id)"
    " VALUES ('ten_silico', 'pod_x', 'pod_alpha')",
  ],
)
def test_a_stored_id_of_the_wrong_kind_is_refused(postgres: Postgres, statement: str) -> None:
  with postgres.superuser() as superuser:
    superuser.execute(
      sqlalchemy.text(
        "INSERT INTO client_pods (id, tenant_id, name) VALUES ('pod_alpha', 'ten_silico', 'Alpha')"
      )
    )
    with pytest.raises(IntegrityError, match="violates check constraint"):
      superuser.execute(sqlalchemy.text(statement))


def test_a_candidate_has_at_most_one_active_lock(postgres: Postgres) -> None:
  lock = sqlalchemy.text(
    "INSERT INTO exclusivity_locks (tenant_id, candidate_id, client_pod_id, taken_at)"
    " VALUES ('ten_silico', 'cand_one', :pod, :taken_at)"
  )
  with postgres.superuser() as superuser:
    superuser.execute(
      sqlalchemy.text(
        "INSERT INTO client_pods (id, tenant_id, name)"
        " VALUES ('pod_alpha', 'ten_silico', 'Alpha'), ('pod_beta', 'ten_silico', 'Beta')"
      )
    )
    superuser.execute(lock, {"pod": "pod_alpha", "taken_at": "2026-12-01"})

    with pytest.raises(IntegrityError, match="exclusivity_locks_one_holder"):
      superuser.execute(lock, {"pod": "pod_beta", "taken_at": "2026-12-02"})


def test_an_app_role_that_bypasses_row_level_security_stops_the_migration(
  cluster: Cluster,
) -> None:
  name = f"bypass_{uuid.uuid4().hex}"
  cluster.create_database(name)
  with autocommit(cluster.superuser_url) as superuser:
    superuser.execute(sqlalchemy.text("ALTER ROLE talentflow_app BYPASSRLS"))
  try:
    with pytest.raises(
      DBAPIError, match="talentflow_app must not be a superuser or have BYPASSRLS"
    ):
      migrate(cluster.url(name, login=OWNER))
  finally:
    with autocommit(cluster.superuser_url) as superuser:
      superuser.execute(sqlalchemy.text("ALTER ROLE talentflow_app NOBYPASSRLS"))
