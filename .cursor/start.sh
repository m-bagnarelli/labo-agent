#!/usr/bin/env bash
# Per-boot startup for the labo-agent Cloud Agent environment.
#
# Brings up the local Postgres server and reconciles the schema/seed. The API
# and the LabWin mock run as visible foreground processes via `terminals`, so
# they are intentionally NOT started here. This script must be idempotent and
# return once Postgres is ready.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$HOME/venv"
PGDATA="$HOME/pgdata"
PGBIN="/usr/lib/postgresql/16/bin"
PGPORT=5432
DB_NAME=labo_agent

cd "$REPO_ROOT"
export PATH="$PGBIN:$PATH"

if [ ! -f "$PGDATA/PG_VERSION" ]; then
  echo "postgres cluster missing at $PGDATA; run .cursor/install.sh first" >&2
  exit 1
fi

if ! pg_ctl -D "$PGDATA" status >/dev/null 2>&1; then
  pg_ctl -D "$PGDATA" -o "-p $PGPORT -k /tmp" -l "$HOME/pg.log" -w start
fi
until pg_isready -h localhost -p "$PGPORT" -q; do sleep 1; done

if ! psql -h localhost -p "$PGPORT" -U postgres -tAc \
      "SELECT 1 FROM pg_database WHERE datname='$DB_NAME'" | grep -q 1; then
  psql -h localhost -p "$PGPORT" -U postgres -c "CREATE DATABASE $DB_NAME" >/dev/null
fi

# shellcheck disable=SC1091
source "$VENV/bin/activate"
alembic upgrade head
python -m scripts.seed_tenants

echo "postgres ready on localhost:$PGPORT/$DB_NAME"
