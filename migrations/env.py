"""Alembic runs every migration against `MIGRATION_DATABASE_URL`, online only.

That URL logs in as the role that owns the schema, never as a member of `talentflow_app`. It needs
CREATEROLE the first time, to create the app roles; it need not be a superuser. The app's own URL
is a different setting.
"""

import os

import sqlalchemy
from alembic import context
from sqlalchemy.pool import NullPool

from talentflow.adapters.postgres import sqlalchemy_url

# NullPool: tests copy the migrated database as a template, which fails while a pooled
# connection to it stays open.
engine = sqlalchemy.create_engine(
  sqlalchemy_url(os.environ["MIGRATION_DATABASE_URL"]), poolclass=NullPool
)
with engine.connect() as connection:
  context.configure(connection=connection, transaction_per_migration=True)
  with context.begin_transaction():
    context.run_migrations()
