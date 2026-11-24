#!/usr/bin/env bash
set -Eeuo pipefail

# Historical --restore-db ran AFTER services restarted, risking live DB writes.
# Operator-reviewed recovery must restore an isolated DB BEFORE any app starts.
echo 'BLOCKED: legacy automatic rollback is retired. Follow docs/deployment/rollback.md.' >&2
exit 2

BACKUP_DIR=${1:?usage: rollback.sh /var/backups/advisor24/TIMESTAMP [--restore-db]}
APP_DIR=${APP_DIR:-/opt/advisor24}
WEB_SERVICE=${WEB_SERVICE:-advisor24-web.service}
WORKER_SERVICE=${WORKER_SERVICE:-advisor24-worker.service}
REPORTER_SERVICE=${REPORTER_SERVICE:-advisor24-reporter.service}
PREVIOUS_RELEASE=$(cat "$BACKUP_DIR/previous_release")

[[ -n "$PREVIOUS_RELEASE" && -d "$PREVIOUS_RELEASE" ]] || { echo "previous release is unavailable" >&2; exit 1; }

systemctl stop "$WORKER_SERVICE" || true
systemctl stop "$REPORTER_SERVICE" || true
systemctl stop "$WEB_SERVICE" || true
ln -sfn "$PREVIOUS_RELEASE" "$APP_DIR/current.next"
mv -Tf "$APP_DIR/current.next" "$APP_DIR/current"
systemctl daemon-reload
systemctl start "$WEB_SERVICE"

for attempt in {1..20}; do
  if curl --fail --silent --show-error http://127.0.0.1:8080/health >/dev/null; then
    break
  fi
  sleep 1
  if [[ "$attempt" == 20 ]]; then
    echo "web health check failed after rollback" >&2
    exit 1
  fi
done

systemctl start "$WORKER_SERVICE"
if [[ -f "$PREVIOUS_RELEASE/reporter_worker.py" ]]; then
  systemctl start "$REPORTER_SERVICE"
else
  systemctl disable "$REPORTER_SERVICE" >/dev/null 2>&1 || true
fi
systemctl is-active --quiet "$WEB_SERVICE"
systemctl is-active --quiet "$WORKER_SERVICE"
if [[ -f "$PREVIOUS_RELEASE/reporter_worker.py" ]]; then
  systemctl is-active --quiet "$REPORTER_SERVICE"
fi

if [[ "${2:-}" == "--restore-db" ]]; then
  [[ -f "$BACKUP_DIR/postgresql.dump" ]] || { echo "database backup not found" >&2; exit 1; }
  set -a
  # shellcheck disable=SC1091
  source "$APP_DIR/.env"
  set +a
  PG_URL=${DATABASE_URL/postgresql+psycopg:/postgresql:}
  pg_restore --clean --if-exists --no-owner --dbname="$PG_URL" "$BACKUP_DIR/postgresql.dump" >/dev/null 2>"$BACKUP_DIR/rollback-postgresql.error"
fi

echo "ROLLBACK OK"
echo "release=$PREVIOUS_RELEASE"
echo "web_health=ok"
echo "worker_service=active"
if [[ -f "$PREVIOUS_RELEASE/reporter_worker.py" ]]; then
  echo "reporter_service=active"
else
  echo "reporter_service=not-present-in-rolled-back-release"
fi
