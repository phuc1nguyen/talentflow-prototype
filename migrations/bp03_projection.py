"""Approved Shortlist projection DDL called by the BP03 migration."""

from alembic import op

RECRUITER = "app.recruiter_can_access(tenant_id, client_pod_id, confidentiality_tier)"


def upgrade_projection() -> None:
  op.execute("""
    CREATE TABLE approved_shortlist_revisions (
      tenant_id text NOT NULL REFERENCES tenants(id),
      source_shortlist_id text NOT NULL
        CHECK (source_shortlist_id ~ '^ssl_[a-z0-9][a-z0-9_]{0,63}$'),
      revision integer NOT NULL CHECK (revision > 0),
      client_pod_id text,
      requisition_id text NOT NULL CHECK (requisition_id ~ '^req_[a-z0-9][a-z0-9_]{0,63}$'),
      confidentiality_tier smallint NOT NULL CHECK (confidentiality_tier BETWEEN 1 AND 3),
      approved_at timestamptz NOT NULL,
      approved_by_actor_id text NOT NULL
        CHECK (approved_by_actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      redaction_profile text NOT NULL CHECK (redaction_profile = 'guest'),
      redaction_version text NOT NULL CHECK (length(redaction_version) > 0),
      candidates jsonb NOT NULL
        CHECK (jsonb_typeof(candidates) = 'array' AND candidates <> '[]'::jsonb),
      withdrawn_at timestamptz CHECK (withdrawn_at >= approved_at),
      PRIMARY KEY (tenant_id, source_shortlist_id, revision),
      FOREIGN KEY (tenant_id, client_pod_id) REFERENCES client_pods(tenant_id, id)
    )
  """)
  op.execute("ALTER TABLE approved_shortlist_revisions ENABLE ROW LEVEL SECURITY")
  op.execute("ALTER TABLE approved_shortlist_revisions FORCE ROW LEVEL SECURITY")
  op.execute(f"""
    CREATE POLICY scoped_read ON approved_shortlist_revisions FOR SELECT TO talentflow_app
      USING ({RECRUITER})
  """)
  op.execute(f"""
    CREATE POLICY scoped_insert ON approved_shortlist_revisions FOR INSERT TO talentflow_app
      WITH CHECK ({RECRUITER})
  """)
  op.execute(f"""
    CREATE POLICY scoped_withdrawal ON approved_shortlist_revisions FOR UPDATE TO talentflow_app
      USING ({RECRUITER} AND withdrawn_at IS NULL)
      WITH CHECK ({RECRUITER} AND withdrawn_at IS NOT NULL)
  """)
  op.execute("GRANT SELECT, INSERT ON approved_shortlist_revisions TO talentflow_app")
  # A row lock also needs UPDATE privilege on a column. Only withdrawal can change.
  op.execute("GRANT UPDATE (withdrawn_at) ON approved_shortlist_revisions TO talentflow_app")


def downgrade_projection() -> None:
  op.execute("DROP TABLE approved_shortlist_revisions")
