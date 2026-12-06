"""Sharing's publication, grant, session and operation rows."""

from sqlalchemy import Column, DateTime, Integer, MetaData, SmallInteger, Table, Text
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

publications = Table(
  "sharing_publications",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("id", Text, primary_key=True),
  Column("source_shortlist_id", Text, nullable=False),
  Column("revision", Integer, nullable=False),
  Column("client_pod_id", Text),
  Column("confidentiality_tier", SmallInteger, nullable=False),
  Column("published_by_actor_id", Text, nullable=False),
  Column("published_at", DateTime(timezone=True), nullable=False),
  Column("replaced_at", DateTime(timezone=True)),
  Column("packet", JSONB, nullable=False),
)

grants = Table(
  "sharing_grants",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("publication_id", Text, primary_key=True),
  Column("id", Text, primary_key=True),
  Column("issued_at", DateTime(timezone=True), nullable=False),
  Column("expires_at", DateTime(timezone=True), nullable=False),
  Column("redeemed_at", DateTime(timezone=True)),
  Column("revoked_at", DateTime(timezone=True)),
)

sessions = Table(
  "sharing_read_sessions",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("publication_id", Text, primary_key=True),
  Column("handle_hash", Text, primary_key=True),
  Column("grant_id", Text, nullable=False),
  Column("expires_at", DateTime(timezone=True), nullable=False),
)

operations = Table(
  "sharing_operations",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("actor_id", Text, primary_key=True),
  Column("operation_key_hash", Text, primary_key=True),
  Column("publication_id", Text, nullable=False),
  Column("grant_id", Text, nullable=False),
  Column("fingerprint", Text, nullable=False),
)
