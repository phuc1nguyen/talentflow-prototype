"""What row-level security guarantees a module owner, proved as the app role."""

import sqlalchemy
from support import Postgres

READABLE = sqlalchemy.text("""
  SELECT format('%I.%I', n.nspname, c.relname)
  FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
  WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
    AND c.relkind IN ('r', 'p', 'v', 'm')
    AND has_table_privilege('talentflow_app', c.oid, 'SELECT')
""")


def test_a_connection_without_context_sees_nothing(postgres: Postgres) -> None:
  with postgres.app() as connection:
    relations = list(connection.execute(READABLE).scalars())
    counts = {
      relation: connection.execute(sqlalchemy.text(f"SELECT count(*) FROM {relation}")).scalar_one()
      for relation in relations
    }

  assert "public.tenants" in counts
  assert set(counts.values()) == {0}
