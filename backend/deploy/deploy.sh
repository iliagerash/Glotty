#!/usr/bin/env bash
# Deploys Glotty to the server: copies the code, installs, migrates, builds
# the web app, restarts both services. Run from the repository root:
#
#     backend/deploy/deploy.sh
#
# First time only, see backend/README.md (Deploy): the database roles, the
# server's .env, and the two systemd units.
set -euo pipefail

SERVER=${GLOTTY_SERVER:-webadmin@46.224.133.10}
API_URL=${GLOTTY_PUBLIC_API_URL:-http://46.224.133.10:8100}
started=$SECONDS
step() { printf '\n== %s (%ds elapsed)\n' "$1" $((SECONDS - started)); }

step "copying code and data"
# Code folders mirror the repository (--delete); data/ only gains files, so
# score caches written on the server stay.
rsync -az --delete --exclude .venv --exclude __pycache__ --exclude .pytest_cache --exclude .ruff_cache \
    backend "$SERVER:glotty/"
rsync -az --delete --exclude node_modules --exclude .next apps packages "$SERVER:glotty/"
rsync -az package.json package-lock.json "$SERVER:glotty/"
rsync -az --exclude morph prompts data "$SERVER:glotty/"

ssh "$SERVER" API_URL="$API_URL" bash -s <<'REMOTE'
set -euo pipefail
started=$SECONDS
step() { printf '\n== server: %s (%ds elapsed)\n' "$1" $((SECONDS - started)); }
cd ~/glotty/backend
step "installing the backend"
~/.local/bin/uv sync --extra ml --locked
step "migrating the database"
~/.local/bin/uv run --no-sync alembic upgrade head
~/.local/bin/uv run --no-sync glotty db seed
cd ~/glotty
step "installing and building the web app (API at $API_URL)"
npm ci --no-audit --no-fund
NEXT_PUBLIC_API_URL="$API_URL" npm run build
step "restarting"
sudo systemctl restart glotty-api glotty-web
sleep 3
systemctl --no-pager --lines=0 status glotty-api glotty-web | grep -E "●|Active:"
REMOTE

step "done"
echo "Web: http://46.224.133.10:3000  API: $API_URL/health (the detector models load for a minute after a restart)"
