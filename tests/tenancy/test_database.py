"""The `Database` seam: every transaction runs in a Scope, and no login may skip the policies."""

import pytest
import sqlalchemy
from sqlalchemy.exc import InvalidRequestError
from support import CARBON_BANK, PASSWORD, Postgres, recruiter

from talentflow.adapters.postgres import Database
from talentflow.core.tenancy import ActorId, ReviewerActorScope, ShortlistId, ShortlistScope

TENANTS = sqlalchemy.text("SELECT id FROM tenants")


def test_a_transaction_reads_its_scopes_tenant_only(database: Database) -> None:
  with database.transaction(recruiter()) as connection:
    silico = set(connection.execute(TENANTS).scalars())
  with database.transaction(recruiter(tenant=CARBON_BANK)) as connection:
    carbon_bank = set(connection.execute(TENANTS).scalars())

  assert (silico, carbon_bank) == ({"ten_silico"}, {"ten_carbon_bank"})


def test_a_pooled_connection_forgets_the_last_transactions_context(database: Database) -> None:
  debrief_actor = ActorId("act_debrief")
  with database.transaction(
    recruiter(tenant=CARBON_BANK), debrief_actor=debrief_actor
  ) as connection:
    before = set(connection.execute(TENANTS).scalars())
    assert connection.execute(sqlalchemy.text("SELECT app.debrief_actor_id()")).scalar_one() == (
      debrief_actor.value
    )
    pooled = connection.connection.dbapi_connection
  assert pooled is not None

  cursor = pooled.cursor()
  cursor.execute("""
    SELECT current_setting('app.tenant_id', true), app.debrief_actor_id(),
           (SELECT count(*) FROM tenants)
  """)
  after = cursor.fetchone()
  pooled.rollback()

  assert before == {"ten_carbon_bank"}
  assert after == ("", None, 0)


def test_a_statement_after_commit_is_refused(database: Database) -> None:
  with database.transaction(recruiter()) as connection:
    connection.commit()
    with pytest.raises(InvalidRequestError):
      connection.execute(TENANTS)


def test_an_actor_scope_clears_other_fields_and_does_not_persist(database: Database) -> None:
  context = sqlalchemy.text("""
    SELECT app.actor_id(), app.shortlist_id(), app.clearance(), app.pod_ids(),
           app.debrief_actor_id()
  """)
  reviewer = ReviewerActorScope(CARBON_BANK, ActorId("act_reviewer"))
  shortlist = ShortlistScope(CARBON_BANK, ShortlistId("shl_publication"))
  debrief_actor = ActorId("act_debrief")
  with database.transaction(reviewer, debrief_actor=debrief_actor) as connection:
    assert tuple(connection.execute(context).one()) == ("act_reviewer", None, None, [], None)
  with database.transaction(shortlist, debrief_actor=debrief_actor) as connection:
    assert tuple(connection.execute(context).one()) == (None, "shl_publication", None, [], None)
  with database.transaction(recruiter(tenant=CARBON_BANK)) as connection:
    assert tuple(connection.execute(context).one()) == (None, None, 3, [], None)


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
