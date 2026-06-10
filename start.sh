#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Activate virtualenv
source .venv/bin/activate

# Run pending migrations
echo "Running migrations..."
alembic upgrade head

# Seed default content (idempotent)
echo "Seeding..."
python -m app.seed

# Start the app
echo "Starting uvicorn..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
