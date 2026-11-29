#!/usr/bin/env sh
# Nightly dump of the staging database, kept for KEEP_DAYS days. Run on the VM from the repo root
# (cron line in deploy/README.md). Restore: deploy/README.md, "Backups".
#
# Notes and chat messages are encrypted in the dump, but emails and birth dates are not: keep the folder
# private, and remember a dump is useless without the ENCRYPTION_KEY it was made with.
set -eu

cd "$(dirname "$0")/.."
BACKUP_DIR="${BACKUP_DIR:-$HOME/moodflow-backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
COMPOSE="docker compose -f docker-compose.staging.yml --env-file .env.staging"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
file="$BACKUP_DIR/moodflow-$(date -u +%Y%m%dT%H%M%SZ).dump"

# Custom format: compressed, and pg_restore can bring back single tables.
$COMPOSE exec -T postgres-db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$file.part"
mv "$file.part" "$file"
chmod 600 "$file"

find "$BACKUP_DIR" -name 'moodflow-*.dump' -mtime +"$KEEP_DAYS" -delete
echo "Backup written: $file"
