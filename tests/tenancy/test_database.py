"""The `Database` seam: every transaction runs in a Scope, and no login may skip the policies."""

import pytest
import sqlalchemy
from sqlalchemy.exc import InvalidRequestError
from support import CARBON_BANK, PASSWORD, Postgres, recruiter

from talentflow.adapters.postgres import Database
from talentflow.core.tenancy import AssignmentId, AssignmentScope, ShortlistId, ShortlistScope

TENANTS = sqlalchemy.text("SELECT id FROM tenants")


def test_a_transaction_reads_its_scopes_tenant_only(database: Database) -> None:
  with database.transaction(recruiter()) as connection:
    silico = set(connection.execute(TENANTS).scalars())
  with database.transaction(recruiter(tenant=CARBON_BANK)) as connection:
    carbon_bank = set(connection.execute(TENANTS).scalars())

  assert (silico, carbon_bank) == ({"ten_silico"}, {"ten_carbon_bank"})


def test_a_pooled_connection_forgets_the_last_transactions_context(database: Database) -> None:
  with database.transaction(recruiter(tenant=CARBON_BANK)) as connection:
    before = set(connection.execute(TENANTS).scalars())
    pooled = connection.connection.dbapi_connection
  assert pooled is not None

  cursor = pooled.cursor()
  cursor.execute("""
    SELECT current_setting('app.tenant_id', true), (SELECT count(*) FROM tenants)
  """)
  after = cursor.fetchone()
  pooled.rollback()

  assert before == {"ten_carbon_bank"}
  assert after == ("", 0)


def test_a_statement_after_commit_is_refused(database: Database) -> None:
  with database.transaction(recruiter()) as connection:
    connection.commit()
    with pytest.raises(InvalidRequestError):
      connection.execute(TENANTS)


def test_a_shortlist_scope_clears_recruiter_fields_and_does_not_persist(database: Database) -> None:
  context = sqlalchemy.text("SELECT app.shortlist_id(), app.clearance(), app.pod_ids()")
  shortlist = ShortlistScope(CARBON_BANK, ShortlistId("shl_publication"))
  with database.transaction(shortlist) as connection:
    assert tuple(connection.execute(context).one()) == ("shl_publication", None, [])
  with database.transaction(recruiter(tenant=CARBON_BANK)) as connection:
    assert tuple(connection.execute(context).one()) == (None, 3, [])


def test_an_assignment_scope_sets_only_its_assignment_and_does_not_persist(
  database: Database,
) -> None:
  context = sqlalchemy.text(
    "SELECT app.assignment_id(), app.shortlist_id(), app.clearance(), app.pod_ids()"
  )
  assignment = AssignmentScope(CARBON_BANK, AssignmentId("asg_reviewer"))
  with database.transaction(assignment) as connection:
    assert tuple(connection.execute(context).one()) == ("asg_reviewer", None, None, [])
  with database.transaction(recruiter(tenant=CARBON_BANK)) as connection:
    assert tuple(connection.execute(context).one()) == (None, None, 3, [])


def test_a_schema_owner_login_is_refused(postgres: Postgres) -> None:
  with pytest.raises(ValueError, match="non-owner member"):
    Database(postgres.owner_url)


def test_a_superuser_login_is_refused(postgres: Postgres) -> None:
  with pytest.raises(ValueError, match="row-level security would not apply"):
    Database(postgres.superuser_url)


def test_a_login_with_bypassrls_is_refused(postgres: Postgres) -> None:
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      sqlalchemy.text(f"CREATE ROLE talentflow_bypasser LOGIN BYPASSRLS PASSWORD '{PASSWORD}'")
    )
  url = postgres.app_url.replace("talentflow_tester:", "talentflow_bypasser:")

  with pytest.raises(ValueError, match="row-level security would not apply"):
    Database(url)


@pytest.mark.parametrize(
  "definer_owner",
  ["talentflow_lock_reader", "talentflow_directory_reader", "talentflow_panel_reader"],
)
def test_a_login_in_a_definer_functions_owner_role_is_refused(
  postgres: Postgres, definer_owner: str
) -> None:
  login = f"talentflow_in_{definer_owner.removeprefix('talentflow_')}"
  with postgres.bypassing_rls() as superuser:
    superuser.execute(
      sqlalchemy.text(
        f"CREATE ROLE {login} LOGIN PASSWORD '{PASSWORD}' IN ROLE talentflow_app, {definer_owner}"
      )
    )
  url = postgres.app_url.replace("talentflow_tester:", f"{login}:")

  with pytest.raises(ValueError, match="no role that owns a definer function"):
    Database(url)
