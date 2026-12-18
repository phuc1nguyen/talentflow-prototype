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

candidates = Table(
  "intake_candidates",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("id", Text, primary_key=True),
  Column("confidentiality_tier", SmallInteger, nullable=False),
  Column("cv_sha256", Text, nullable=False),
)

candidate_details = Table(
  "intake_candidate_details",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("candidate_id", Text, primary_key=True),
  Column("content", LargeBinary, nullable=False),
  Column("family_name", Text, nullable=False),
  Column("middle_name", Text, nullable=False),
  Column("given_name", Text, nullable=False),
  Column("family_accent_free", Text, nullable=False),
  Column("middle_accent_free", Text, nullable=False),
  Column("given_accent_free", Text, nullable=False),
)

cv_uploads = Table(
  "intake_cv_uploads",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("requester_id", Text, primary_key=True),
  Column("operation_key", Text, primary_key=True),
  Column("candidate_id", Text, nullable=False),
  Column("pod_id", Text),
  Column("confidentiality_tier", SmallInteger, nullable=False),
  Column("requisition_id", Text, nullable=False),
  Column("filename", Text, nullable=False),
  Column("pdpa_consent_ts", DateTime(timezone=True), nullable=False),
  Column("policy_version", Text, nullable=False),
  Column("criteria", JSONB, nullable=False),
  Column("clearance_marker", Text),
  Column("fingerprint", Text, nullable=False),
  Column("job_id", Text, nullable=False),
  Column("scoring_model", Text, nullable=False),
)
