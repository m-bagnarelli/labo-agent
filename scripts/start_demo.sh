#!/bin/sh
# What the demo container runs (Dockerfile): migrate, seed, serve.
set -e
# Signs the panel's sessions. New on every start unless one is given.
export ADMIN_API_TOKEN="${ADMIN_API_TOKEN:-$(python -c 'import secrets; print(secrets.token_hex(32))')}"
alembic upgrade head
python -m scripts.seed_tenants
python -m scripts.seed_demo
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
