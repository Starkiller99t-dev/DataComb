#!/bin/sh
# Runs once, the first time the Postgres volume is created (docker-entrypoint-initdb.d).
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_password="$TDB_APP_PASSWORD" -v ro_password="$TDB_RO_PASSWORD" \
  -f /sql/init_readonly.sql
