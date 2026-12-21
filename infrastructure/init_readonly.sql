-- Provisions the database roles. Run ONCE per database as an administrator (not as the API):
--
--   psql "$ADMIN_URL" -v app_password=... -v ro_password=... -f init_readonly.sql
--
-- docker-compose runs it automatically through the postgres image's initdb hook.
--
-- Three identities, least privilege each:
--   admin         creates roles; never used by the API
--   tdb_app       the API and the worker. Owns the "public" and "analysis" schemas; not a superuser,
--                 cannot create roles or databases
--   tdb_readonly  the analyst only. SELECT on the "analysis" schema (cleaned tables) and nothing else:
--                 cannot see users, password hashes, raw uploads or the audit log, cannot write or
--                 alter anything, 5 s statement timeout, 20 connections.
-- Even if a bug let a non-SELECT statement through the query compiler, the database would refuse it.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tdb_app') THEN
    CREATE ROLE tdb_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tdb_readonly') THEN
    CREATE ROLE tdb_readonly LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT CONNECTION LIMIT 20;
  END IF;
END $$;

ALTER ROLE tdb_app      PASSWORD :'app_password';
ALTER ROLE tdb_readonly PASSWORD :'ro_password';
ALTER ROLE tdb_readonly SET statement_timeout = '5s';
ALTER ROLE tdb_readonly SET default_transaction_read_only = on;
ALTER ROLE tdb_readonly SET search_path = analysis;

DO $$
BEGIN
  EXECUTE format('ALTER DATABASE %I OWNER TO tdb_app', current_database());
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO tdb_readonly', current_database());
END $$;

ALTER SCHEMA public OWNER TO tdb_app;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

CREATE SCHEMA IF NOT EXISTS analysis AUTHORIZATION tdb_app;
REVOKE ALL ON SCHEMA analysis FROM PUBLIC;
GRANT USAGE ON SCHEMA analysis TO tdb_readonly;

-- Cleaned tables the API creates later are readable by the analyst automatically; nothing else is.
ALTER DEFAULT PRIVILEGES FOR ROLE tdb_app IN SCHEMA analysis GRANT SELECT ON TABLES TO tdb_readonly;
