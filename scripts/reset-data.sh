#!/usr/bin/env bash
# Empties every database table except users, alembic_version and audit_log (append-only) in the running compose stack.
# Needed so a developer can start a test run from scratch without recreating sign-in accounts;
# it is a thin wrapper around `python -m app.reset_data`, which asks for confirmation first.
# Usage: bash scripts/reset-data.sh [--yes] [--reseed]
set -euo pipefail

# Run from the repository root no matter where the script is called from.
cd "$(dirname "${BASH_SOURCE[0]}")/.."

docker compose up -d --wait db

# The backend image copies the code at build time, so rebuild it to use the current reset code.
docker compose build api

# `run` is interactive, so the confirmation question works; --no-deps leaves the API running.
docker compose run --rm --no-deps api python -m app.reset_data "$@"
