"""Intake: Requisitions, Candidates held once per Tenant, and the consented CV uploads."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# A Candidate is two tables (see docs/agents/tenancy.md): every Recruiter within Clearance reads
# `intake_candidates`, locked or not; `intake_candidate_details` is hidden while another Client
# Pod holds an Exclusivity Lock, and reaches the tier through `intake_candidates`.
VISIBLE_CANDIDATE = """
  tenant_id = app.tenant_id()
  AND EXISTS (
    SELECT FROM intake_candidates AS candidate
    WHERE candidate.tenant_id = intake_candidate_details.tenant_id
      AND candidate.id = intake_candidate_details.candidate_id
  )
  AND app.foreign_lock_taken_at(candidate_id) IS NULL
"""


def upgrade() -> None:
  op.execute("""
    CREATE TABLE intake_requisitions (
      tenant_id text NOT NULL REFERENCES tenants (id),
      id text NOT NULL CHECK (id ~ '^req_[a-z0-9][a-z0-9_]{0,63}$'),
      pod_id text,
      title text NOT NULL CHECK (length(title) > 0),
      policy_version text NOT NULL CHECK (length(policy_version) > 0),
      criteria jsonb NOT NULL CHECK (jsonb_typeof(criteria) = 'array'),
      PRIMARY KEY (tenant_id, id),
      FOREIGN KEY (tenant_id, pod_id) REFERENCES client_pods (tenant_id, id)
    )
  """)
  op.execute("ALTER TABLE intake_requisitions ENABLE ROW LEVEL SECURITY")
  op.execute("ALTER TABLE intake_requisitions FORCE ROW LEVEL SECURITY")
  op.execute("""
    CREATE POLICY recruiter_read ON intake_requisitions FOR SELECT TO talentflow_app
      USING (app.recruiter_can_access(tenant_id, pod_id, 1::smallint))
  """)
  op.execute("GRANT SELECT ON intake_requisitions TO talentflow_app")

  op.execute("""
    CREATE TABLE intake_candidates (
      tenant_id text NOT NULL REFERENCES tenants (id),
      id text NOT NULL CHECK (id ~ '^cand_[a-z0-9][a-z0-9_]{0,63}$'),
      confidentiality_tier smallint NOT NULL DEFAULT 1 CHECK (confidentiality_tier BETWEEN 1 AND 3),
      cv_sha256 text NOT NULL CHECK (cv_sha256 ~ '^[0-9a-f]{64}$'),
      PRIMARY KEY (tenant_id, id),
      UNIQUE (tenant_id, cv_sha256),
      UNIQUE (tenant_id, id, confidentiality_tier)
    );
    ALTER TABLE intake_candidates ENABLE ROW LEVEL SECURITY;
    ALTER TABLE intake_candidates FORCE ROW LEVEL SECURITY;
    CREATE POLICY within_clearance ON intake_candidates FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND app.within_clearance(confidentiality_tier));
    CREATE POLICY add_unlocked_within_clearance ON intake_candidates FOR INSERT TO talentflow_app
      WITH CHECK (
        tenant_id = app.tenant_id()
        AND app.within_clearance(confidentiality_tier)
        AND app.foreign_lock_taken_at(id) IS NULL
      );
    GRANT SELECT, INSERT ON intake_candidates TO talentflow_app
  """)

  op.execute(f"""
    CREATE TABLE intake_candidate_details (
      tenant_id text NOT NULL,
      candidate_id text NOT NULL,
      content bytea NOT NULL CHECK (
        octet_length(content) BETWEEN 5 AND 10485760
        AND substring(content FROM 1 FOR 5) = convert_to('%PDF-', 'UTF8')
      ),
      family_name text NOT NULL CHECK (length(family_name) BETWEEN 1 AND 100),
      middle_name text NOT NULL CHECK (length(middle_name) <= 100),
      given_name text NOT NULL CHECK (length(given_name) BETWEEN 1 AND 100),
      family_accent_free text NOT NULL CHECK (length(family_accent_free) > 0),
      middle_accent_free text NOT NULL,
      given_accent_free text NOT NULL CHECK (length(given_accent_free) > 0),
      PRIMARY KEY (tenant_id, candidate_id),
      FOREIGN KEY (tenant_id, candidate_id) REFERENCES intake_candidates (tenant_id, id)
    );
    ALTER TABLE intake_candidate_details ENABLE ROW LEVEL SECURITY;
    ALTER TABLE intake_candidate_details FORCE ROW LEVEL SECURITY;
    CREATE POLICY full_record ON intake_candidate_details FOR SELECT TO talentflow_app
      USING ({VISIBLE_CANDIDATE});
    CREATE POLICY add_full_record ON intake_candidate_details FOR INSERT TO talentflow_app
      WITH CHECK (
        {VISIBLE_CANDIDATE}
        AND EXISTS (
          SELECT FROM intake_candidates AS candidate
          WHERE candidate.tenant_id = intake_candidate_details.tenant_id
            AND candidate.id = intake_candidate_details.candidate_id
            AND candidate.cv_sha256 = encode(sha256(intake_candidate_details.content), 'hex')
        )
      );
    GRANT SELECT, INSERT ON intake_candidate_details TO talentflow_app
  """)

  # Search reads the directory: every Candidate within Clearance, with only what other pods may
  # see. Skills and seniority join it once a CV parser supplies them.
  op.execute("""
    CREATE VIEW intake_candidate_directory WITH (security_invoker = true) AS
      SELECT
        candidate.id,
        foreign_lock.taken_at AS locked_at,
        foreign_lock.taken_at IS NOT NULL AS locked
      FROM intake_candidates AS candidate
      CROSS JOIN LATERAL (
        SELECT app.foreign_lock_taken_at(candidate.id) AS taken_at
      ) AS foreign_lock;
    GRANT SELECT ON intake_candidate_directory TO talentflow_app
  """)

  # One row per admitted operation: the receipt of its key and fingerprint, the consent, the
  # frozen Requisition policy and the Screening Job the upload was handed to. Screening's
  # migration points its jobs at this row; nothing here points at Screening.
  op.execute("""
    CREATE TABLE intake_cv_uploads (
      tenant_id text NOT NULL REFERENCES tenants (id),
      requester_id text NOT NULL CHECK (requester_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      operation_key text NOT NULL CHECK (operation_key ~ '^[0-9a-f]{32}$'),
      candidate_id text NOT NULL,
      pod_id text,
      confidentiality_tier smallint NOT NULL CHECK (confidentiality_tier BETWEEN 1 AND 3),
      requisition_id text NOT NULL,
      filename text NOT NULL CHECK (length(filename) BETWEEN 5 AND 255),
      pdpa_consent_ts timestamptz NOT NULL CHECK (isfinite(pdpa_consent_ts)),
      policy_version text NOT NULL,
      criteria jsonb NOT NULL CHECK (jsonb_typeof(criteria) = 'array'),
      clearance_marker text CHECK (clearance_marker IS NULL OR confidentiality_tier = 3),
      fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
      job_id text NOT NULL,
      pod_scope text GENERATED ALWAYS AS (coalesce(pod_id, '')) STORED,
      PRIMARY KEY (tenant_id, requester_id, operation_key),
      UNIQUE (tenant_id, job_id),
      UNIQUE (tenant_id, job_id, candidate_id, requester_id, confidentiality_tier, pod_scope),
      FOREIGN KEY (tenant_id, pod_id) REFERENCES client_pods (tenant_id, id),
      FOREIGN KEY (tenant_id, requisition_id) REFERENCES intake_requisitions (tenant_id, id),
      FOREIGN KEY (tenant_id, candidate_id, confidentiality_tier)
        REFERENCES intake_candidates (tenant_id, id, confidentiality_tier)
    );
    ALTER TABLE intake_cv_uploads ENABLE ROW LEVEL SECURITY;
    ALTER TABLE intake_cv_uploads FORCE ROW LEVEL SECURITY;
    CREATE POLICY recruiter_read ON intake_cv_uploads FOR SELECT TO talentflow_app
      USING (app.recruiter_can_access(tenant_id, pod_id, confidentiality_tier));
    CREATE POLICY recruiter_insert ON intake_cv_uploads FOR INSERT TO talentflow_app
      WITH CHECK (
        app.recruiter_can_access(tenant_id, pod_id, confidentiality_tier)
        AND EXISTS (
          SELECT FROM intake_requisitions AS requisition
          WHERE requisition.tenant_id = intake_cv_uploads.tenant_id
            AND requisition.id = intake_cv_uploads.requisition_id
            AND requisition.pod_id IS NOT DISTINCT FROM intake_cv_uploads.pod_id
            AND requisition.policy_version = intake_cv_uploads.policy_version
            AND requisition.criteria = intake_cv_uploads.criteria
        )
        AND EXISTS (
          SELECT FROM intake_candidate_details AS details
          WHERE details.tenant_id = intake_cv_uploads.tenant_id
            AND details.candidate_id = intake_cv_uploads.candidate_id
        )
      );
    GRANT SELECT, INSERT ON intake_cv_uploads TO talentflow_app
  """)


def downgrade() -> None:
  op.execute("DROP VIEW intake_candidate_directory")
  op.execute("""
    DROP TABLE intake_cv_uploads, intake_candidate_details, intake_candidates, intake_requisitions
  """)
