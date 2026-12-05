"""The `Database` seam: every transaction runs in a Scope, and no login may skip the policies."""

import pytest
import sqlalchemy
from sqlalchemy.exc import InvalidRequestError
from support import CARBON_BANK, PASSWORD, Postgres, recruiter

from talentflow.adapters.postgres import Database

TENANTS = sqlalchemy.text("SELECT id FROM tenants")


def test_a_transaction_reads_its_scopes_tenant_only(database: Database) -> None:
  with database.transaction(recruiter()) as connection:
    silico = set(connection.execute(TENANTS).scalars())
  with database.transaction(recruiter(tenant=CARBON_BANK)) as connection:
    carbon_bank = set(connection.execute(TENANTS).scalars())

  assert (silico, carbon_bank) == ({"ten_silico"}, {"ten_carbon_bank"})


def test_a_pooled_connection_forgets_the_last_transactions_context(database: Database) -> None:
  with database.transaction(recruiter()) as connection:
    before = set(connection.execute(TENANTS).scalars())
    pooled = connection.connection.dbapi_connection
  assert pooled is not None

  cursor = pooled.cursor()
  cursor.execute("SELECT current_setting('app.tenant_id', true), (SELECT count(*) FROM tenants)")
  after = cursor.fetchone()
  pooled.rollback()

  assert before == {"ten_silico"}
  assert after == ("", 0)


def test_a_statement_after_commit_is_refused(database: Database) -> None:
  with database.transaction(recruiter()) as connection:
    connection.commit()
    with pytest.raises(InvalidRequestError):
      connection.execute(TENANTS)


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
