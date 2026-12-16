"""Intake: Requisitions, Candidates held once per Tenant, and the consented CV uploads."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

DIRECTORY_ROLE = "talentflow_directory_reader"

# A Candidate is two tables (see docs/agents/tenancy.md). Both are hidden from the app while
# another Client Pod holds an Exclusivity Lock: `intake_candidates` because its tier and CV hash
# are not the other pod's to read, `intake_candidate_details` because it holds the CV. Search reads
# `intake_candidate_directory`, which runs as its own role and shows locked Candidates by id only.
VISIBLE_CANDIDATE = """
  tenant_id = app.tenant_id()
  AND EXISTS (
    SELECT FROM intake_candidates AS candidate
    WHERE candidate.tenant_id = intake_candidate_details.tenant_id
      AND candidate.id = intake_candidate_details.candidate_id
  )
  AND app.foreign_lock_taken_at(candidate_id) IS NULL
"""


def _create_directory_role() -> None:
  # Roles are cluster-wide. A second database may already have the role.
  op.execute(f"""
    DO $$
    BEGIN
      CREATE ROLE {DIRECTORY_ROLE} NOLOGIN NOINHERIT;
    EXCEPTION WHEN duplicate_object OR unique_violation THEN
      NULL;
    END
    $$
  """)
  op.execute(f"""
    DO $$
    BEGIN
      IF EXISTS (
        SELECT FROM pg_catalog.pg_roles AS role
        WHERE role.rolname = '{DIRECTORY_ROLE}' AND (
          role.rolcanlogin OR role.rolsuper OR role.rolbypassrls OR role.rolcreaterole
          OR role.rolcreatedb OR role.rolreplication OR EXISTS (
            SELECT FROM pg_catalog.pg_auth_members AS membership
            WHERE membership.member = role.oid
          )
        )
      ) OR pg_catalog.pg_has_role('talentflow_app', '{DIRECTORY_ROLE}', 'MEMBER') THEN
        RAISE EXCEPTION '{DIRECTORY_ROLE} must be an isolated, non-login directory role';
      END IF;
    END
    $$
  """)


def upgrade() -> None:
  _create_directory_role()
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
    CREATE POLICY unlocked_within_clearance ON intake_candidates FOR SELECT TO talentflow_app
      USING (
        tenant_id = app.tenant_id()
        AND app.within_clearance(confidentiality_tier)
        AND app.foreign_lock_taken_at(id) IS NULL
      );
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
  # see. The app cannot read another pod's locked Candidate, so the view calls a definer function
  # owned by the directory role, which reads the id and tier of every Candidate within Clearance
  # and returns only the id. Skills and seniority join it once a CV parser supplies them.
  op.execute(f"""
    GRANT USAGE ON SCHEMA app, public TO {DIRECTORY_ROLE};
    GRANT EXECUTE ON FUNCTION app.foreign_lock_taken_at(text) TO {DIRECTORY_ROLE};
    GRANT SELECT (tenant_id, id, confidentiality_tier) ON intake_candidates TO {DIRECTORY_ROLE};
    CREATE POLICY directory_within_clearance ON intake_candidates FOR SELECT TO {DIRECTORY_ROLE}
      USING (tenant_id = app.tenant_id() AND app.within_clearance(confidentiality_tier));

    CREATE FUNCTION app.candidate_directory()
      RETURNS TABLE (id text, locked_at timestamptz, locked boolean)
      LANGUAGE sql STABLE SECURITY DEFINER
      SET search_path = pg_catalog, pg_temp
      BEGIN ATOMIC
        SELECT candidate.id, foreign_lock.taken_at, foreign_lock.taken_at IS NOT NULL
        FROM public.intake_candidates AS candidate
        CROSS JOIN LATERAL (
          SELECT app.foreign_lock_taken_at(candidate.id) AS taken_at
        ) AS foreign_lock;
      END;
    REVOKE EXECUTE ON FUNCTION app.candidate_directory() FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION app.candidate_directory() TO talentflow_app;

    GRANT {DIRECTORY_ROLE} TO CURRENT_USER WITH INHERIT FALSE, SET TRUE;
    GRANT CREATE ON SCHEMA app TO {DIRECTORY_ROLE};
    ALTER FUNCTION app.candidate_directory() OWNER TO {DIRECTORY_ROLE};
    REVOKE CREATE ON SCHEMA app FROM {DIRECTORY_ROLE};

    CREATE VIEW intake_candidate_directory WITH (security_invoker = true) AS
      SELECT id, locked_at, locked FROM app.candidate_directory();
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
  # The role stays because other databases in the cluster may be using it.
  op.execute(f"""
    DROP VIEW intake_candidate_directory;
    SET LOCAL ROLE {DIRECTORY_ROLE};
    DROP FUNCTION app.candidate_directory();
    RESET ROLE;
    DROP TABLE intake_cv_uploads, intake_candidate_details, intake_candidates, intake_requisitions;
    REVOKE EXECUTE ON FUNCTION app.foreign_lock_taken_at(text) FROM {DIRECTORY_ROLE};
    REVOKE USAGE ON SCHEMA app, public FROM {DIRECTORY_ROLE}
  """)
