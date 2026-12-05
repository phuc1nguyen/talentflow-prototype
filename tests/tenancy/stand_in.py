"""The test-only tables that stand in for Candidates: the pattern intake (#10) copies."""

STAND_IN_SQL = """
  CREATE TABLE stand_in_candidates (
    id text PRIMARY KEY CHECK (id ~ '^cand_[a-z0-9][a-z0-9_]{0,63}$'),
    tenant_id text NOT NULL REFERENCES tenants (id),
    tier smallint NOT NULL DEFAULT 1 CHECK (tier BETWEEN 1 AND 3),
    skills text[] NOT NULL,
    seniority text NOT NULL,
    UNIQUE (tenant_id, id)
  );
  CREATE TABLE stand_in_candidate_details (
    candidate_id text PRIMARY KEY,
    tenant_id text NOT NULL,
    name text NOT NULL,
    email text NOT NULL,
    FOREIGN KEY (tenant_id, candidate_id) REFERENCES stand_in_candidates (tenant_id, id)
  );
  CREATE TABLE stand_in_notes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id text NOT NULL,
    candidate_id text NOT NULL,
    client_pod_id text NOT NULL,
    body text NOT NULL,
    FOREIGN KEY (tenant_id, candidate_id) REFERENCES stand_in_candidates (tenant_id, id),
    FOREIGN KEY (tenant_id, client_pod_id) REFERENCES client_pods (tenant_id, id)
  );

  ALTER TABLE stand_in_candidates ENABLE ROW LEVEL SECURITY;
  ALTER TABLE stand_in_candidates FORCE ROW LEVEL SECURITY;
  ALTER TABLE stand_in_candidate_details ENABLE ROW LEVEL SECURITY;
  ALTER TABLE stand_in_candidate_details FORCE ROW LEVEL SECURITY;
  ALTER TABLE stand_in_notes ENABLE ROW LEVEL SECURITY;
  ALTER TABLE stand_in_notes FORCE ROW LEVEL SECURITY;

  CREATE POLICY within_clearance ON stand_in_candidates FOR SELECT TO talentflow_app
    USING (tenant_id = app.tenant_id() AND app.within_clearance(tier));
  CREATE POLICY add_unlocked_within_clearance ON stand_in_candidates
    FOR INSERT TO talentflow_app
    WITH CHECK (
      tenant_id = app.tenant_id()
      AND app.within_clearance(tier)
      AND app.foreign_lock_taken_at(id) IS NULL
    );
  CREATE POLICY change_unlocked_within_clearance ON stand_in_candidates
    FOR UPDATE TO talentflow_app
    USING (
      tenant_id = app.tenant_id()
      AND app.within_clearance(tier)
      AND app.foreign_lock_taken_at(id) IS NULL
    )
    WITH CHECK (
      tenant_id = app.tenant_id()
      AND app.within_clearance(tier)
      AND app.foreign_lock_taken_at(id) IS NULL
    );

  CREATE POLICY full_record ON stand_in_candidate_details FOR SELECT TO talentflow_app
    USING (
      tenant_id = app.tenant_id()
      AND EXISTS (
        SELECT FROM stand_in_candidates AS candidate
        WHERE candidate.id = stand_in_candidate_details.candidate_id
      )
      AND app.foreign_lock_taken_at(candidate_id) IS NULL
    );
  CREATE POLICY add_full_record ON stand_in_candidate_details FOR INSERT TO talentflow_app
    WITH CHECK (
      tenant_id = app.tenant_id()
      AND EXISTS (
        SELECT FROM stand_in_candidates AS candidate
        WHERE candidate.id = stand_in_candidate_details.candidate_id
      )
      AND app.foreign_lock_taken_at(candidate_id) IS NULL
    );
  CREATE POLICY change_full_record ON stand_in_candidate_details FOR UPDATE TO talentflow_app
    USING (
      tenant_id = app.tenant_id()
      AND EXISTS (
        SELECT FROM stand_in_candidates AS candidate
        WHERE candidate.id = stand_in_candidate_details.candidate_id
      )
      AND app.foreign_lock_taken_at(candidate_id) IS NULL
    )
    WITH CHECK (
      tenant_id = app.tenant_id()
      AND EXISTS (
        SELECT FROM stand_in_candidates AS candidate
        WHERE candidate.id = stand_in_candidate_details.candidate_id
      )
      AND app.foreign_lock_taken_at(candidate_id) IS NULL
    );

  CREATE POLICY own_pods ON stand_in_notes FOR SELECT TO talentflow_app
    USING (
      tenant_id = app.tenant_id()
      AND client_pod_id = ANY (app.pod_ids())
      AND EXISTS (
        SELECT FROM stand_in_candidates AS candidate
        WHERE candidate.id = stand_in_notes.candidate_id
      )
    );

  CREATE VIEW stand_in_candidate_directory WITH (security_invoker = true) AS
    SELECT
      candidate.id,
      candidate.skills,
      candidate.seniority,
      foreign_lock.taken_at AS locked_at,
      foreign_lock.taken_at IS NOT NULL AS locked
    FROM stand_in_candidates AS candidate
    CROSS JOIN LATERAL (SELECT app.foreign_lock_taken_at(candidate.id) AS taken_at) AS foreign_lock;

  GRANT SELECT, INSERT, UPDATE ON stand_in_candidates, stand_in_candidate_details
    TO talentflow_app;
  GRANT SELECT ON stand_in_notes, stand_in_candidate_directory TO talentflow_app;
"""
