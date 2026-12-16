-- The local database's roles and database, run as the superuser by `just db`. Safe to run again.
SELECT 'CREATE ROLE talentflow_owner LOGIN CREATEROLE PASSWORD ''owner'''
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'talentflow_owner') \gexec
SELECT 'CREATE DATABASE talentflow OWNER talentflow_owner'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'talentflow') \gexec
-- The first migration creates talentflow_app too, and accepts one that already exists.
SELECT 'CREATE ROLE talentflow_app NOLOGIN'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'talentflow_app') \gexec
SELECT 'CREATE ROLE talentflow_local LOGIN PASSWORD ''local'' IN ROLE talentflow_app'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'talentflow_local') \gexec
