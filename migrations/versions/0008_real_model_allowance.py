"""Intake and Screening: the Scoring model a Screening Job asks for, and the real-model allowance.

The app role gets no privilege on `intake_model_allowance`: it reaches the table only through the
two definer functions, so it can neither read the visitors' hashes nor reset its own count.
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

SCORING_MODEL = "text NOT NULL DEFAULT 'mock' CHECK (scoring_model IN ('mock', 'real'))"
TODAY = "(now() AT TIME ZONE 'utc')::date"


def upgrade() -> None:
  op.execute(f"ALTER TABLE screening_jobs ADD COLUMN scoring_model {SCORING_MODEL}")
  op.execute(f"ALTER TABLE intake_cv_uploads ADD COLUMN scoring_model {SCORING_MODEL}")

  op.execute("""
    CREATE TABLE intake_model_allowance (
      day date NOT NULL,
      visitor text NOT NULL CHECK (visitor ~ '^[0-9a-f]{64}$'),
      used integer NOT NULL CHECK (used > 0),
      PRIMARY KEY (day, visitor)
    );
    REVOKE ALL ON intake_model_allowance FROM PUBLIC
  """)
  # One advisory lock per transaction serializes every take until its upload commits or rolls
  # back, so concurrent takes see each other's counts and the total cap holds exactly.
  op.execute(f"""
    CREATE FUNCTION app.take_real_model_run(visitor text, per_visitor integer, total integer)
      RETURNS boolean
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER
      SET search_path = pg_catalog, pg_temp
    AS $$
    #variable_conflict use_column
    DECLARE
      today date := {TODAY};
      taken integer;
    BEGIN
      IF per_visitor < 1 OR total < 1 THEN
        RETURN false;
      END IF;
      PERFORM pg_advisory_xact_lock(hashtext('app.take_real_model_run'));
      DELETE FROM public.intake_model_allowance AS old WHERE old.day < today;
      IF (SELECT coalesce(sum(spent.used), 0) FROM public.intake_model_allowance AS spent
          WHERE spent.day = today) >= total THEN
        RETURN false;
      END IF;
      INSERT INTO public.intake_model_allowance AS allowance (day, visitor, used)
        VALUES (today, take_real_model_run.visitor, 1)
        ON CONFLICT (day, visitor) DO UPDATE SET used = allowance.used + 1
          WHERE allowance.used < per_visitor
        RETURNING allowance.used INTO taken;
      RETURN taken IS NOT NULL;
    END
    $$
  """)
  op.execute(f"""
    CREATE FUNCTION app.real_model_runs_left(visitor text, per_visitor integer, total integer)
      RETURNS integer
      LANGUAGE sql STABLE SECURITY DEFINER
      SET search_path = pg_catalog, pg_temp
      RETURN greatest(0, least(
        per_visitor - coalesce((
          SELECT mine.used FROM public.intake_model_allowance AS mine
          WHERE mine.day = {TODAY} AND mine.visitor = real_model_runs_left.visitor
        ), 0),
        total - coalesce((
          SELECT sum(spent.used) FROM public.intake_model_allowance AS spent
          WHERE spent.day = {TODAY}
        ), 0)
      ))
  """)
  op.execute("""
    REVOKE EXECUTE ON FUNCTION app.take_real_model_run(text, integer, integer),
      app.real_model_runs_left(text, integer, integer) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION app.take_real_model_run(text, integer, integer),
      app.real_model_runs_left(text, integer, integer) TO talentflow_app
  """)


def downgrade() -> None:
  op.execute("DROP FUNCTION app.real_model_runs_left(text, integer, integer)")
  op.execute("DROP FUNCTION app.take_real_model_run(text, integer, integer)")
  op.execute("DROP TABLE intake_model_allowance")
  op.execute("ALTER TABLE intake_cv_uploads DROP COLUMN scoring_model")
  op.execute("ALTER TABLE screening_jobs DROP COLUMN scoring_model")
