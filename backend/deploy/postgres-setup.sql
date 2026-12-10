-- One-time Postgres setup for Glotty, run as a superuser on the server:
--
--     sudo -u postgres psql -v owner_password="'<password>'" -v api_password="'<another password>'" -f postgres-setup.sql
--
-- Two roles:
--   glotty_owner  owns the database and its tables; Alembic migrations connect as it.
--   glotty_api    what the API connects as (DATABASE_URL): table rights only, via
--                 default privileges, so it can't create or alter tables. The
--                 append-only rule for events (no UPDATE or DELETE) is added by the
--                 migration that creates that table.

CREATE ROLE glotty_owner LOGIN PASSWORD :owner_password;
CREATE ROLE glotty_api LOGIN PASSWORD :api_password;

CREATE DATABASE glotty OWNER glotty_owner;
\connect glotty

-- Postgres 15+: the public schema belongs to the database owner; nobody else may create in it.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO glotty_api;
ALTER DEFAULT PRIVILEGES FOR ROLE glotty_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO glotty_api;
ALTER DEFAULT PRIVILEGES FOR ROLE glotty_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO glotty_api;
