#!/usr/bin/env bash
# One-command live verification on a real PostgreSQL 16 instance.
#
#   PGHOST=localhost PGPORT=5432 PGUSER=postgres ./scripts/verify_pg16.sh
#
# It creates a dedicated database (default member_space_2150), runs the migration
# round-trip, `alembic check`, the full test suite and finally drops the
# database again. Nothing outside that database is touched.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PGHOST="${PGHOST:-localhost}"
PGPORT="${PGPORT:-5432}"
PGUSER="${PGUSER:-postgres}"
APP_DB="${APP_DB:-member_space_2150}"
export PGPASSWORD="${PGPASSWORD:-}"

PSQL=(psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d postgres -v ON_ERROR_STOP=1)
URL="postgresql+psycopg://${DB_USER:-$PGUSER}${DB_PASSWORD:+:$DB_PASSWORD}@${PGHOST}:${PGPORT}/${APP_DB}"

cleanup() {
  "${PSQL[@]}" -c "DROP DATABASE IF EXISTS ${APP_DB}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

"${PSQL[@]}" -c "DROP DATABASE IF EXISTS ${APP_DB}"
"${PSQL[@]}" -c "CREATE DATABASE ${APP_DB} ENCODING 'UTF8'"

export DATABASE_URL="$URL"
export IMAGE_SIGNING_SECRET="${IMAGE_SIGNING_SECRET:-local-verification-secret}"

echo "== alembic upgrade head =="
python -m alembic -c alembic.ini upgrade head
echo "== alembic check =="
python -m alembic -c alembic.ini check
echo "== alembic downgrade base =="
python -m alembic -c alembic.ini downgrade base
echo "== alembic upgrade head (again) =="
python -m alembic -c alembic.ini upgrade head

echo "== server version and tables =="
"${PSQL[@]}" -d "$APP_DB" -c "SELECT version();"
"${PSQL[@]}" -d "$APP_DB" -c "\dt"

echo "== pytest (live PostgreSQL) =="
APP_TEST_DATABASE_URL="$URL" python -m pytest -q tests

echo "PostgreSQL verification finished."
