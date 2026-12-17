"""Scorecards' rows, as migrations 0005 and 0006 create them."""

from sqlalchemy import Column, DateTime, Integer, MetaData, SmallInteger, Table, Text
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

rubrics = Table(
  "scorecard_rubrics",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("id", Text, primary_key=True),
  Column("revision", Integer, primary_key=True),
  Column("requisition_id", Text, nullable=False),
  Column("criteria", JSONB, nullable=False),
  Column("created_at", DateTime(timezone=True), nullable=False),
)

panels = Table(
  "scorecard_panels",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("id", Text, primary_key=True),
  Column("requisition_id", Text, nullable=False),
  Column("candidate_id", Text, nullable=False),
  Column("client_pod_id", Text),
  Column("confidentiality_tier", SmallInteger, nullable=False),
  Column("source_shortlist_id", Text, nullable=False),
  Column("shortlist_revision", Integer, nullable=False),
  Column("candidate_label", Text, nullable=False),
  Column("pages", JSONB, nullable=False),
  Column("rubric_id", Text, nullable=False),
  Column("rubric_revision", Integer, nullable=False),
  Column("owner_actor_id", Text, nullable=False),
  Column("created_at", DateTime(timezone=True), nullable=False),
  Column("closed_at", DateTime(timezone=True)),
  Column("operation_key", Text, nullable=False),
)

assignments = Table(
  "scorecard_assignments",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("id", Text, primary_key=True),
  Column("panel_id", Text, nullable=False),
  Column("reviewer_label", Text, nullable=False),
  Column("issued_at", DateTime(timezone=True), nullable=False),
  Column("expires_at", DateTime(timezone=True), nullable=False),
)

submissions = Table(
  "scorecard_submissions",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("assignment_id", Text, primary_key=True),
  Column("panel_id", Text, nullable=False),
  Column("rubric_id", Text, nullable=False),
  Column("rubric_revision", Integer, nullable=False),
  Column("submitted_at", DateTime(timezone=True), nullable=False),
)

ratings = Table(
  "scorecard_ratings",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("panel_id", Text, nullable=False),
  Column("assignment_id", Text, primary_key=True),
  Column("criterion_key", Text, primary_key=True),
  Column("rating", SmallInteger, nullable=False),
  Column("reason", Text, nullable=False),
)

debriefs = Table(
  "scorecard_debriefs",
  metadata,
  Column("tenant_id", Text, primary_key=True),
  Column("id", Text, primary_key=True),
  Column("panel_id", Text, nullable=False),
  Column("decision", Text, nullable=False),
  Column("reason", Text, nullable=False),
  Column("actor_id", Text, nullable=False),
  Column("recorded_at", DateTime(timezone=True), nullable=False),
  Column("supersedes_id", Text),
)
