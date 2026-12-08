"""SQLAlchemy expressions for the tables owned by Intake."""

from sqlalchemy import (
  Column,
  DateTime,
  LargeBinary,
  MetaData,
  SmallInteger,
  Table,
  Text,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

requisitions = Table(
  "intake_requisitions",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("id", Text, primary_key=True),
  Column("pod_id", Text),
  Column("title", Text, nullable=False),
  Column("policy_version", Text, nullable=False),
  Column("criteria", JSONB, nullable=False),
)

cv_uploads = Table(
  "intake_cv_uploads",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("candidate_id", Text, primary_key=True),
  Column("pod_id", Text),
  Column("confidentiality_tier", SmallInteger, nullable=False),
  Column("requisition_id", Text, nullable=False),
  Column("requester_id", Text, nullable=False),
  Column("filename", Text, nullable=False),
  Column("content", LargeBinary, nullable=False),
  Column("clearance_marker", Text),
  Column("family_name", Text, nullable=False),
  Column("middle_name", Text, nullable=False),
  Column("given_name", Text, nullable=False),
  Column("family_accent_free", Text, nullable=False),
  Column("middle_accent_free", Text, nullable=False),
  Column("given_accent_free", Text, nullable=False),
  Column("pdpa_consent_ts", DateTime(timezone=True), nullable=False),
  Column("policy_version", Text, nullable=False),
  Column("criteria", JSONB, nullable=False),
)

operations = Table(
  "intake_operations",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("actor_id", Text, primary_key=True),
  Column("operation_key", Text, primary_key=True),
  Column("pod_id", Text),
  Column("confidentiality_tier", SmallInteger, nullable=False),
  Column("fingerprint", Text, nullable=False),
  Column("job_id", Text, nullable=False),
)
