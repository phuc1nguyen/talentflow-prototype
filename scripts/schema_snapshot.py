"""Migrate a fresh Postgres 16 to head and print its schema, to diff two migration histories.

`uv run --locked python scripts/schema_snapshot.py [--roundtrip] > schema.txt`

The snapshot is `pg_dump --schema-only --no-owner` followed by the catalog facts it omits or
spreads out: roles and memberships, row-level security flags, policies, grants and owners.
`--roundtrip` downgrades to base and upgrades to head again before the snapshot.
"""

import argparse
import os
import re
from typing import LiteralString
from urllib.parse import urlsplit, urlunsplit

import psycopg
from alembic import command
from alembic.config import Config
from testcontainers.community.postgres import PostgresContainer

ALEMBIC_INI = os.path.join(os.path.dirname(__file__), "..", "alembic.ini")
OWNER = "talentflow_owner"
PASSWORD = "synthetic"
DATABASE = "talentflow_snapshot"
CATALOG: dict[str, LiteralString] = {
  "roles": """
    SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin,
      rolreplication, rolbypassrls
    FROM pg_roles WHERE rolname LIKE 'talentflow%' ORDER BY rolname
  """,
  "role memberships": """
    SELECT role.rolname, member.rolname, admin_option, inherit_option, set_option
    FROM pg_auth_members
    JOIN pg_roles AS role ON role.oid = roleid
    JOIN pg_roles AS member ON member.oid = member
    WHERE role.rolname LIKE 'talentflow%' ORDER BY 1, 2
  """,
  "schemas": """
    SELECT nspname, pg_get_userbyid(nspowner), nspacl::text FROM pg_namespace
    WHERE nspname IN ('app', 'public') ORDER BY nspname
  """,
  "row level security": """
    SELECT relname, relkind, pg_get_userbyid(relowner), relrowsecurity, relforcerowsecurity
    FROM pg_class WHERE relnamespace IN ('app'::regnamespace, 'public'::regnamespace)
    ORDER BY relname
  """,
  "functions": """
    SELECT pronamespace::regnamespace, proname, pg_get_function_identity_arguments(oid),
      pg_get_userbyid(proowner), prosecdef, provolatile, proacl::text
    FROM pg_proc WHERE pronamespace IN ('app'::regnamespace, 'public'::regnamespace)
    ORDER BY 1, 2, 3
  """,
  "policies": "SELECT * FROM pg_policies ORDER BY schemaname, tablename, policyname",
  "table grants": """
    SELECT grantor, grantee, table_schema, table_name, privilege_type, is_grantable
    FROM information_schema.role_table_grants
    WHERE table_schema IN ('app', 'public') ORDER BY 1, 2, 3, 4, 5
  """,
  "column grants": """
    SELECT grantor, grantee, table_schema, table_name, column_name, privilege_type, is_grantable
    FROM information_schema.role_column_grants
    WHERE table_schema IN ('app', 'public') ORDER BY 1, 2, 3, 4, 5, 6
  """,
  "function grants": """
    SELECT grantor, grantee, routine_schema, routine_name, privilege_type, is_grantable
    FROM information_schema.role_routine_grants
    WHERE routine_schema IN ('app', 'public') ORDER BY 1, 2, 3, 4, 5
  """,
}
# pg_dump 16.10 and later fence the script with a random key on every run.
RESTRICT_KEY = re.compile(r"^\\(un)?restrict \S+$", re.MULTILINE)


def _database_url(url: str, *, login: str | None = None) -> str:
  parts = urlsplit(url)
  if login is not None:
    parts = parts._replace(netloc=f"{login}:{PASSWORD}@{parts.hostname}:{parts.port}")
  return urlunsplit(parts._replace(path=f"/{DATABASE}"))


def _dump(container: PostgresContainer) -> str:
  code, output = container.get_wrapped_container().exec_run(
    ["pg_dump", "--schema-only", "--no-owner", "-U", container.username, DATABASE]
  )
  if code != 0 or not isinstance(output, bytes):
    raise RuntimeError(f"pg_dump failed: {output!r}")
  return RESTRICT_KEY.sub("", output.decode())


def _catalog(superuser_url: str) -> str:
  sections: list[str] = []
  with psycopg.connect(superuser_url) as connection:
    for name, query in CATALOG.items():
      rows = connection.execute(query).fetchall()
      sections.append(f"-- {name}\n" + "\n".join("\t".join(map(str, row)) for row in rows))
  return "\n\n".join(sections)


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--roundtrip", action="store_true", help="downgrade to base and back first")
  roundtrip: bool = parser.parse_args().roundtrip

  with PostgresContainer("postgres:16", driver=None) as container:
    admin_url = container.get_connection_url()
    with psycopg.connect(admin_url, autocommit=True) as superuser:
      superuser.execute(f"CREATE ROLE {OWNER} LOGIN CREATEROLE PASSWORD '{PASSWORD}'")
      superuser.execute(f"CREATE DATABASE {DATABASE} OWNER {OWNER}")
    os.environ["MIGRATION_DATABASE_URL"] = _database_url(admin_url, login=OWNER)
    config = Config(ALEMBIC_INI)
    command.upgrade(config, "head")
    if roundtrip:
      command.downgrade(config, "base")
      command.upgrade(config, "head")
    print(_dump(container))
    print(_catalog(_database_url(admin_url)))


if __name__ == "__main__":
  main()
