#!/usr/bin/env bash
set -o errexit

# Render Free web services do not include Pre-Deploy commands or interactive shell access.
# Run idempotent MongoDB migrations cleanly before booting Gunicorn.
python manage.py migrate --noinput
python manage.py ensure_super_admin

# Single-worker + 2 threads keeps memory comfortably inside Render's 512 MB free-tier cap.
exec gunicorn hirelens.wsgi:application \
  --bind "0.0.0.0:${PORT:-8000}" \
  --workers 1 \
  --threads 2 \
  --timeout 120 \
  --max-requests 500 \
  --max-requests-jitter 50
