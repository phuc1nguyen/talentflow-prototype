"""SQL for the joint projection. Other adapters use the transaction-bound interface."""

from sqlalchemy import Column, DateTime, Integer, MetaData, SmallInteger, Table, Text
from sqlalchemy.dialects.postgresql import JSONB

approved_shortlist_revisions = Table(
  "approved_shortlist_revisions",
  MetaData(),
  Column("tenant_id", Text, primary_key=True),
  Column("source_shortlist_id", Text, primary_key=True),
  Column("revision", Integer, primary_key=True),
  Column("client_pod_id", Text),
  Column("requisition_id", Text),
  Column("confidentiality_tier", SmallInteger),
  Column("approved_at", DateTime(timezone=True)),
  Column("approved_by_actor_id", Text),
  Column("redaction_profile", Text),
  Column("redaction_version", Text),
  Column("candidates", JSONB),
  Column("withdrawn_at", DateTime(timezone=True)),
)
