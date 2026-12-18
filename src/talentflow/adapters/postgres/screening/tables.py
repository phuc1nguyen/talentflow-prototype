"""Screening's jobs and Evaluations, scoped to the Candidate CV upload."""

from sqlalchemy import Column, DateTime, Integer, MetaData, SmallInteger, Table, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

metadata = MetaData()

jobs = Table(
  "screening_jobs",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("id", Text, primary_key=True),
  Column("pod_id", Text),
  Column("confidentiality_tier", SmallInteger, nullable=False),
  Column("candidate_id", Text, nullable=False),
  Column("requester_id", Text, nullable=False),
  Column("requester_pod_ids", ARRAY(Text), nullable=False),
  Column("requester_clearance", SmallInteger, nullable=False),
  Column("status", Text, nullable=False),
  Column("attempt", Integer, nullable=False),
  Column("lease_token", Uuid),
  Column("lease_expires_at", DateTime(timezone=True)),
  Column("triage_reason", Text),
  Column("created_at", DateTime(timezone=True), nullable=False),
  Column("scoring_model", Text, nullable=False),
)

evaluations = Table(
  "screening_evaluations",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("job_id", Text, primary_key=True),
  Column("candidate_id", Text, nullable=False),
  Column("pod_id", Text),
  Column("confidentiality_tier", SmallInteger, nullable=False),
  Column("result", JSONB, nullable=False),
)

dispositions = Table(
  "screening_dispositions",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("job_id", Text, primary_key=True),
  Column("revision", Integer, primary_key=True),
  Column("decision", Text, nullable=False),
  Column("rationale", Text, nullable=False),
  Column("actor_id", Text, nullable=False),
  Column("recorded_at", DateTime(timezone=True), nullable=False),
)

approvals = Table(
  "screening_approvals",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("job_id", Text, primary_key=True),
  Column("revision", Integer, primary_key=True),
  Column("rationale", Text, nullable=False),
  Column("actor_id", Text, nullable=False),
  Column("approved_at", DateTime(timezone=True), nullable=False),
)
