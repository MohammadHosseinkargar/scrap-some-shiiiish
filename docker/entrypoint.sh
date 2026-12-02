#!/bin/sh
# Container entrypoint: wait for PostgreSQL, migrate, then run the requested command.
set -e

echo "waiting for PostgreSQL at the configured DATABASE_URL ..."
tries=0
until python -c "from app.database import check_database; check_database()" >/dev/null 2>&1; do
    tries=$((tries + 1))
    if [ "$tries" -ge 30 ]; then
        echo "PostgreSQL is still unreachable after 60s; check DATABASE_URL and the db service." >&2
        exit 1
    fi
    sleep 2
done

# Idempotent: creates missing tables and adds missing columns/indexes only.
python -m app.migrations

# No arguments, or a leading flag (--once, --headed, ...) => run the scraper.
if [ "$#" -eq 0 ] || [ "${1#-}" != "$1" ]; then
    set -- python -m app.scraper "$@"
fi

exec "$@"
