#!/bin/sh
# The evaluation dataset (evals/dataset.json) against the real model, on its own
# database in the demo's Postgres. Costs credits. README «Evaluación».
set -e
cd "$(dirname "$0")/.."
: "${ANTHROPIC_API_KEY:?set ANTHROPIC_API_KEY}"
export ENVIRONMENT=local TENANTS_CONFIG_PATH=tenants.demo.json
export DATABASE_URL="postgresql://postgres:postgres@localhost:${DEMO_DB_PORT:-5544}/labo_agent_eval"
docker compose -f docker-compose.demo.yml up -d --wait db
docker compose -f docker-compose.demo.yml exec -T db sh -c \
  "psql -U postgres -tc \"SELECT 1 FROM pg_database WHERE datname='labo_agent_eval'\" | grep -q 1 || createdb -U postgres labo_agent_eval"
uv run alembic upgrade head 2>/dev/null
uv run python -m scripts.seed_tenants
uv run python -m scripts.seed_practices --tenant labdemo
uv run python -m scripts.seed_practice_aliases --tenant labdemo
uv run python -m scripts.golden --dataset evals/dataset.json --report evals/resultados
