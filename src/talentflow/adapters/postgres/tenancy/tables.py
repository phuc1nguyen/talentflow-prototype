"""The tenancy tables, as migrations 0001 and 0006 create them, for SQLAlchemy Core queries."""

from sqlalchemy import Boolean, Column, DateTime, ForeignKeyConstraint, MetaData, Table, Text, func

metadata = MetaData()

tenants = Table(
  "tenants",
  metadata,
  Column("id", Text, primary_key=True),
  Column("name", Text, nullable=False),
  Column("kind", Text, nullable=False),
  Column("ai_scoring_enabled", Boolean, nullable=False),
)

client_pods = Table(
  "client_pods",
  metadata,
  Column("id", Text, primary_key=True),
  Column("tenant_id", Text, nullable=False),
  Column("name", Text, nullable=False),
  ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
)

exclusivity_locks = Table(
  "exclusivity_locks",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("candidate_id", Text, primary_key=True),
  Column("client_pod_id", Text, nullable=False),
  Column("taken_at", DateTime(timezone=True), primary_key=True, server_default=func.now()),
  Column("released_at", DateTime(timezone=True)),
  ForeignKeyConstraint(["tenant_id", "client_pod_id"], ["client_pods.tenant_id", "client_pods.id"]),
)
