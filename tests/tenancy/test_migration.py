"""The first migration runs as a non-superuser owner, on any database of a cluster that already
has its roles, and undoes itself."""

import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy
from sqlalchemy import Connection, Insert, insert
from sqlalchemy.exc import DBAPIError, IntegrityError
from support import (
  APP_LOGIN,
  OWNER,
  SILICO_PODS,
  Cluster,
  Postgres,
  autocommit,
  downgrade,
  migrate,
  recruiter,
)

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.tenancy.tables import client_pods, exclusivity_locks, metadata
from talentflow.core.tenancy import TenantId


def tenant_ids(connection: Connection) -> set[str]:
  return set(connection.execute(sqlalchemy.text("SELECT id FROM tenants")).scalars())


def test_the_migrator_is_not_a_superuser(postgres: Postgres) -> None:
  with postgres.bypassing_rls() as superuser:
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

  with postgres.bypassing_rls() as superuser:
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

  with postgres.bypassing_rls() as superuser:
    assert tenant_ids(superuser) == {"ten_carbon_bank", "ten_silico"}


def test_both_tenants_are_seeded_with_ids_a_ref_accepts(postgres: Postgres) -> None:
  with postgres.bypassing_rls() as superuser:
    tenants = superuser.execute(sqlalchemy.text("SELECT id, kind FROM tenants ORDER BY id")).all()

  assert [tuple(row) for row in tenants] == [
    ("ten_carbon_bank", "integrated"),
    ("ten_silico", "standalone"),
  ]
  assert [TenantId(row.id).ref.value for row in tenants] == ["ten_carbon_bank", "ten_silico"]


@pytest.mark.parametrize(
  "statement",
  [
    insert(client_pods).values(id="ten_x", tenant_id="ten_silico", name="X"),
    insert(exclusivity_locks).values(
      tenant_id="ten_silico", candidate_id="pod_x", client_pod_id="pod_alpha"
    ),
  ],
  ids=["pod_id", "candidate_id"],
)
def test_a_stored_id_of_the_wrong_kind_is_refused(postgres: Postgres, statement: Insert) -> None:
  with postgres.bypassing_rls() as superuser:
    superuser.execute(insert(client_pods), SILICO_PODS)

    with pytest.raises(IntegrityError, match="violates check constraint"):
      superuser.execute(statement)


def test_a_candidate_has_at_most_one_active_lock(postgres: Postgres) -> None:
  lock = insert(exclusivity_locks).values(tenant_id="ten_silico", candidate_id="cand_one")
  with postgres.bypassing_rls() as superuser:
    superuser.execute(insert(client_pods), SILICO_PODS)
    superuser.execute(
      lock.values(client_pod_id="pod_alpha", taken_at=datetime(2026, 12, 1, tzinfo=UTC))
    )

    with pytest.raises(IntegrityError, match="exclusivity_locks_one_holder"):
      superuser.execute(
        lock.values(client_pod_id="pod_beta", taken_at=datetime(2026, 12, 2, tzinfo=UTC))
      )


@pytest.mark.parametrize(
  ("role", "attribute"),
  [("talentflow_app", "BYPASSRLS"), ("talentflow_lock_reader", "SUPERUSER")],
)
def test_an_app_role_that_bypasses_row_level_security_stops_the_migration(
  cluster: Cluster, role: str, attribute: str
) -> None:
  name = f"bypass_{uuid.uuid4().hex}"
  cluster.create_database(name)
  with autocommit(cluster.superuser_url) as superuser:
    superuser.execute(sqlalchemy.text(f"ALTER ROLE {role} {attribute}"))
  try:
    with pytest.raises(DBAPIError, match=f"{role} must not be a superuser or have BYPASSRLS"):
      migrate(cluster.url(name, login=OWNER))
  finally:
    with autocommit(cluster.superuser_url) as superuser:
      superuser.execute(sqlalchemy.text(f"ALTER ROLE {role} NO{attribute}"))


def test_the_tables_module_matches_the_migrated_schema(postgres: Postgres) -> None:
  with postgres.bypassing_rls() as superuser:
    inspector = sqlalchemy.inspect(superuser)
    migrated = {
      table: {column["name"] for column in inspector.get_columns(table)}
      for table in metadata.tables
    }

  assert migrated == {table.name: set(table.columns.keys()) for table in metadata.tables.values()}
