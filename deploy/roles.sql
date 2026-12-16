-- The Dokku database's logins, run once as the superuser in the service's database, with psql
-- variables owner_password and app_password. Mirrors scripts/local_db.sql: migrations run as
-- talentflow_owner, and the app logs in as talentflow_web, so row-level security applies to it.
SELECT format('CREATE ROLE talentflow_owner LOGIN CREATEROLE PASSWORD %L', :'owner_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'talentflow_owner') \gexec
SELECT format('ALTER DATABASE %I OWNER TO talentflow_owner', current_database()) \gexec
SELECT 'CREATE ROLE talentflow_app NOLOGIN'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'talentflow_app') \gexec
SELECT format('CREATE ROLE talentflow_web LOGIN PASSWORD %L IN ROLE talentflow_app', :'app_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'talentflow_web') \gexec
