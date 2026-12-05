"""Alembic runs every migration against `MIGRATION_DATABASE_URL`, online only."""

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
