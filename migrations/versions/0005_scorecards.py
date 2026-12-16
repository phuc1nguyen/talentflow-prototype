"""Scorecards: independent submissions, revealed when the frozen assignments are complete."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

REVEAL_ROLE = "talentflow_scorecard_reveal"
TABLES = (
  "scorecard_panels",
  "scorecard_assignments",
  "scorecard_submissions",
  "scorecard_debriefs",
)


def _create_reveal_role() -> None:
  # Roles are cluster-wide. A second database may already have the role.
  op.execute(f"""
    DO $$
    BEGIN
      CREATE ROLE {REVEAL_ROLE} NOLOGIN NOINHERIT;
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
        WHERE role.rolname = '{REVEAL_ROLE}' AND (
          role.rolcanlogin OR role.rolsuper OR role.rolbypassrls OR role.rolcreaterole
          OR role.rolcreatedb OR role.rolreplication OR EXISTS (
            SELECT FROM pg_catalog.pg_auth_members AS membership
            WHERE membership.member = role.oid
          )
        )
      ) OR pg_catalog.pg_has_role('talentflow_app', '{REVEAL_ROLE}', 'MEMBER') THEN
        RAISE EXCEPTION '{REVEAL_ROLE} must be an isolated, non-login reveal role';
      END IF;
    END
    $$
  """)


def _create_tables() -> None:
  op.execute("""
    CREATE TABLE public.scorecard_panels (
      tenant_id text NOT NULL REFERENCES public.tenants (id),
      id text NOT NULL CHECK (id ~ '^pan_[a-z0-9][a-z0-9_]{0,63}$'),
      requisition_id text NOT NULL CHECK (requisition_id ~ '^req_[a-z0-9][a-z0-9_]{0,63}$'),
      candidate_id text NOT NULL CHECK (candidate_id ~ '^cand_[a-z0-9][a-z0-9_]{0,63}$'),
      interview_id text NOT NULL CHECK (interview_id ~ '^int_[a-z0-9][a-z0-9_]{0,63}$'),
      completed_at timestamptz NOT NULL,
      candidate_label text NOT NULL CHECK (btrim(candidate_label) <> ''),
      dossier text NOT NULL CHECK (btrim(dossier) <> ''),
      rubric_id text NOT NULL CHECK (rubric_id ~ '^rub_[a-z0-9][a-z0-9_]{0,63}$'),
      rubric_revision integer NOT NULL CHECK (rubric_revision > 0),
      criteria jsonb NOT NULL CHECK (
        CASE WHEN jsonb_typeof(criteria) = 'array' THEN
          jsonb_array_length(criteria) = 2
          AND criteria @> '[{"key":"evidence"},{"key":"risk"}]'::jsonb
        ELSE false END
      ),
      tier smallint NOT NULL CHECK (tier BETWEEN 1 AND 3),
      debrief_actor_id text NOT NULL CHECK (debrief_actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      required_count integer NOT NULL CHECK (required_count > 0),
      submitted_count integer NOT NULL DEFAULT 0
        CHECK (submitted_count BETWEEN 0 AND required_count),
      revealed_at timestamptz,
      PRIMARY KEY (tenant_id, id),
      UNIQUE (tenant_id, id, candidate_id, rubric_id, rubric_revision),
      CHECK ((revealed_at IS NOT NULL) = (submitted_count = required_count))
    );

    CREATE TABLE public.scorecard_assignments (
      tenant_id text NOT NULL,
      panel_id text NOT NULL,
      candidate_id text NOT NULL,
      rubric_id text NOT NULL,
      rubric_revision integer NOT NULL,
      actor_id text NOT NULL CHECK (actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      PRIMARY KEY (tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id),
      FOREIGN KEY (tenant_id, panel_id, candidate_id, rubric_id, rubric_revision)
        REFERENCES public.scorecard_panels (tenant_id, id, candidate_id, rubric_id, rubric_revision)
    );

    CREATE TABLE public.scorecard_submissions (
      tenant_id text NOT NULL,
      panel_id text NOT NULL,
      candidate_id text NOT NULL,
      rubric_id text NOT NULL,
      rubric_revision integer NOT NULL,
      actor_id text NOT NULL,
      id text NOT NULL CHECK (id ~ '^scd_[a-z0-9][a-z0-9_]{0,63}$'),
      evidence_rating smallint NOT NULL CHECK (evidence_rating BETWEEN 1 AND 5),
      evidence_reason text NOT NULL CHECK (
        char_length(evidence_reason) BETWEEN 1 AND 500
        AND evidence_reason !~ '^[[:space:]]|[[:space:]]$'
      ),
      risk_rating smallint NOT NULL CHECK (risk_rating BETWEEN 1 AND 5),
      risk_reason text NOT NULL CHECK (
        char_length(risk_reason) BETWEEN 1 AND 500
        AND risk_reason !~ '^[[:space:]]|[[:space:]]$'
      ),
      submitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id),
      UNIQUE (tenant_id, id),
      FOREIGN KEY (tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id)
        REFERENCES public.scorecard_assignments (
          tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id
        )
    );

    CREATE TABLE public.scorecard_debriefs (
      tenant_id text NOT NULL,
      panel_id text NOT NULL,
      actor_id text NOT NULL CHECK (actor_id ~ '^act_[a-z0-9][a-z0-9_]{0,63}$'),
      decision text NOT NULL CHECK (
        decision IN ('advance_for_next_internal_review', 'hold_for_more_evidence', 'do_not_advance')
      ),
      reason text NOT NULL CHECK (
        char_length(reason) BETWEEN 1 AND 500 AND reason !~ '^[[:space:]]|[[:space:]]$'
      ),
      recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (tenant_id, panel_id),
      FOREIGN KEY (tenant_id, panel_id) REFERENCES public.scorecard_panels (tenant_id, id)
    )
  """)
  for table in TABLES:
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")


def _scope_app() -> None:
  op.execute("""
    CREATE FUNCTION app.actor_id() RETURNS text
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN nullif(current_setting('app.actor_id', true), '');

    CREATE FUNCTION app.debrief_actor_id() RETURNS text
      LANGUAGE sql STABLE PARALLEL SAFE
      RETURN nullif(current_setting('app.debrief_actor_id', true), '');

    CREATE POLICY own_assignment ON public.scorecard_assignments FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND actor_id = app.actor_id());

    CREATE POLICY assigned_reviewer ON public.scorecard_panels FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND EXISTS (
        SELECT FROM public.scorecard_assignments AS assignment
        WHERE (
          assignment.tenant_id, assignment.panel_id, assignment.candidate_id,
          assignment.rubric_id, assignment.rubric_revision
        ) = (
          scorecard_panels.tenant_id, scorecard_panels.id, scorecard_panels.candidate_id,
          scorecard_panels.rubric_id, scorecard_panels.rubric_revision
        )
        AND assignment.actor_id = app.actor_id()
      ));

    CREATE POLICY authorized_debrief ON public.scorecard_panels FOR SELECT TO talentflow_app
      USING (
        tenant_id = app.tenant_id()
        AND debrief_actor_id = app.debrief_actor_id()
        AND app.recruiter_can_access(tenant_id, NULL, tier)
      );

    CREATE POLICY visible_submission ON public.scorecard_submissions FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND EXISTS (
        SELECT FROM public.scorecard_panels AS panel
        WHERE (
          panel.tenant_id, panel.id, panel.candidate_id, panel.rubric_id, panel.rubric_revision
        ) = (
          scorecard_submissions.tenant_id, scorecard_submissions.panel_id,
          scorecard_submissions.candidate_id, scorecard_submissions.rubric_id,
          scorecard_submissions.rubric_revision
        )
        AND (scorecard_submissions.actor_id = app.actor_id() OR panel.revealed_at IS NOT NULL)
      ));

    CREATE POLICY assigned_submission ON public.scorecard_submissions FOR INSERT TO talentflow_app
      WITH CHECK (tenant_id = app.tenant_id() AND actor_id = app.actor_id() AND EXISTS (
        SELECT FROM public.scorecard_assignments AS assignment
        WHERE (
          assignment.tenant_id, assignment.panel_id, assignment.candidate_id,
          assignment.rubric_id, assignment.rubric_revision, assignment.actor_id
        ) = (
          scorecard_submissions.tenant_id, scorecard_submissions.panel_id,
          scorecard_submissions.candidate_id, scorecard_submissions.rubric_id,
          scorecard_submissions.rubric_revision, scorecard_submissions.actor_id
        )
      ));

    CREATE POLICY authorized_debrief ON public.scorecard_debriefs FOR SELECT TO talentflow_app
      USING (tenant_id = app.tenant_id() AND actor_id = app.debrief_actor_id() AND EXISTS (
        SELECT FROM public.scorecard_panels AS panel
        WHERE panel.tenant_id = scorecard_debriefs.tenant_id
          AND panel.id = scorecard_debriefs.panel_id
          AND panel.debrief_actor_id = scorecard_debriefs.actor_id
          AND panel.revealed_at IS NOT NULL
      ));

    CREATE POLICY record_debrief ON public.scorecard_debriefs FOR INSERT TO talentflow_app
      WITH CHECK (tenant_id = app.tenant_id() AND actor_id = app.debrief_actor_id() AND EXISTS (
        SELECT FROM public.scorecard_panels AS panel
        WHERE panel.tenant_id = scorecard_debriefs.tenant_id
          AND panel.id = scorecard_debriefs.panel_id
          AND panel.debrief_actor_id = scorecard_debriefs.actor_id
          AND panel.revealed_at IS NOT NULL
      ));

    GRANT SELECT ON public.scorecard_panels, public.scorecard_assignments,
      public.scorecard_submissions, public.scorecard_debriefs TO talentflow_app;
    GRANT INSERT (tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id, id,
      evidence_rating, evidence_reason, risk_rating, risk_reason)
      ON public.scorecard_submissions TO talentflow_app;
    GRANT INSERT (tenant_id, panel_id, actor_id, decision, reason)
      ON public.scorecard_debriefs TO talentflow_app
  """)


def _install_reveal_trigger() -> None:
  op.execute(f"""
    GRANT USAGE ON SCHEMA app, public TO {REVEAL_ROLE};
    GRANT SELECT (tenant_id, id, required_count, revealed_at),
      UPDATE (submitted_count, revealed_at) ON public.scorecard_panels TO {REVEAL_ROLE};
    GRANT SELECT (tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id)
      ON public.scorecard_assignments, public.scorecard_submissions TO {REVEAL_ROLE};

    CREATE POLICY reveal_tenant ON public.scorecard_panels FOR SELECT TO {REVEAL_ROLE}
      USING (tenant_id = app.tenant_id());
    CREATE POLICY update_reveal ON public.scorecard_panels FOR UPDATE TO {REVEAL_ROLE}
      USING (tenant_id = app.tenant_id() AND revealed_at IS NULL)
      WITH CHECK (tenant_id = app.tenant_id());
    CREATE POLICY reveal_tenant ON public.scorecard_assignments FOR SELECT TO {REVEAL_ROLE}
      USING (tenant_id = app.tenant_id());
    CREATE POLICY reveal_tenant ON public.scorecard_submissions FOR SELECT TO {REVEAL_ROLE}
      USING (tenant_id = app.tenant_id())
  """)
  op.execute("""
    CREATE FUNCTION app.reveal_scorecard_panel() RETURNS trigger
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER
      SET search_path = pg_catalog, pg_temp
      AS $$
      DECLARE
        expected integer;
        assigned integer;
        completed integer;
      BEGIN
        -- The weaker row lock is compatible with the foreign-key key-share locks.
        SELECT panel.required_count INTO STRICT expected
        FROM public.scorecard_panels AS panel
        WHERE panel.tenant_id = NEW.tenant_id AND panel.id = NEW.panel_id
        FOR NO KEY UPDATE;

        -- A separate statement at read committed sees commits that preceded the lock grant.
        SELECT count(*), count(submission.actor_id) INTO assigned, completed
        FROM public.scorecard_assignments AS assignment
        LEFT JOIN public.scorecard_submissions AS submission USING (
          tenant_id, panel_id, candidate_id, rubric_id, rubric_revision, actor_id
        )
        WHERE (
          assignment.tenant_id, assignment.panel_id, assignment.candidate_id,
          assignment.rubric_id, assignment.rubric_revision
        ) = (NEW.tenant_id, NEW.panel_id, NEW.candidate_id, NEW.rubric_id, NEW.rubric_revision);

        IF assigned <> expected THEN
          RAISE EXCEPTION 'The panel does not have its frozen number of assignments';
        END IF;

        UPDATE public.scorecard_panels
        SET submitted_count = completed,
          revealed_at = CASE WHEN completed = expected THEN clock_timestamp() ELSE NULL END
        WHERE tenant_id = NEW.tenant_id AND id = NEW.panel_id AND revealed_at IS NULL;
        RETURN NULL;
      END
      $$
  """)
  op.execute(f"""
    REVOKE EXECUTE ON FUNCTION app.reveal_scorecard_panel() FROM PUBLIC, talentflow_app;
    CREATE TRIGGER reveal_on_submission AFTER INSERT ON public.scorecard_submissions
      FOR EACH ROW EXECUTE FUNCTION app.reveal_scorecard_panel();

    GRANT {REVEAL_ROLE} TO CURRENT_USER WITH INHERIT FALSE, SET TRUE;
    GRANT CREATE ON SCHEMA app TO {REVEAL_ROLE};
    ALTER FUNCTION app.reveal_scorecard_panel() OWNER TO {REVEAL_ROLE};
    REVOKE CREATE ON SCHEMA app FROM {REVEAL_ROLE}
  """)


def upgrade() -> None:
  _create_reveal_role()
  _create_tables()
  _scope_app()
  _install_reveal_trigger()


def downgrade() -> None:
  # The role stays because other databases in the cluster may be using it.
  op.execute(f"""
    DROP TRIGGER reveal_on_submission ON public.scorecard_submissions;
    SET LOCAL ROLE {REVEAL_ROLE};
    DROP FUNCTION app.reveal_scorecard_panel();
    RESET ROLE;
    DROP TABLE public.scorecard_debriefs, public.scorecard_submissions,
      public.scorecard_assignments, public.scorecard_panels;
    DROP FUNCTION app.debrief_actor_id(), app.actor_id();
    REVOKE USAGE ON SCHEMA app, public FROM {REVEAL_ROLE}
  """)
