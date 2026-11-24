#!/usr/bin/env bash
set -Eeuo pipefail

# Retained historical implementation below for reference only. It initializes
# schema and starts pollers automatically, bypassing the reviewed cutover plan.
echo 'BLOCKED: legacy automatic deployment is retired. Follow docs/deployment/production-cutover.md.' >&2
exit 2

ARCHIVE=${1:?usage: deploy.sh /path/to/advisor24-release.zip}
APP_DIR=${APP_DIR:-/opt/advisor24}
WEB_SERVICE=${WEB_SERVICE:-advisor24-web.service}
WORKER_SERVICE=${WORKER_SERVICE:-advisor24-worker.service}
REPORTER_SERVICE=${REPORTER_SERVICE:-advisor24-reporter.service}

if [[ ! -f "$ARCHIVE" ]]; then
  echo "release archive not found" >&2
  exit 2
fi
if [[ ! -f "$APP_DIR/.env" ]]; then
  echo "missing $APP_DIR/.env; create the server configuration before first deploy" >&2
  exit 2
fi
for command in unzip rsync curl systemctl python3; do
  command -v "$command" >/dev/null || { echo "required command missing: $command" >&2; exit 2; }
done

STAMP=$(date -u +%Y%m%d-%H%M%S)
TMP_DIR=$(mktemp -d)
BACKUP_DIR="/var/backups/advisor24/$STAMP"
RELEASE_DIR="$APP_DIR/releases/$STAMP"
mkdir -p "$BACKUP_DIR" "$APP_DIR/releases"
chmod 700 "$BACKUP_DIR"
trap 'rm -rf "$TMP_DIR"' EXIT

fail() {
  echo "DEPLOY FAILED. Backup: $BACKUP_DIR" >&2
  echo "Rollback command: $APP_DIR/deploy/rollback.sh $BACKUP_DIR" >&2
  exit 1
}
trap 'fail' ERR

unzip -q "$ARCHIVE" -d "$TMP_DIR"
SRC_DIR=$(find "$TMP_DIR" -type f -name web_server.py -printf '%h\n' | head -n 1)
[[ -n "$SRC_DIR" ]] || { echo "web_server.py not found in release" >&2; exit 2; }
for required in requirements.txt worker.py web_server.py reporter_worker.py core apps bot; do
  [[ -e "$SRC_DIR/$required" ]] || { echo "release item missing: $required" >&2; exit 2; }
done

# Keep the server's real secrets and operational state outside the release.
install -m 600 "$APP_DIR/.env" "$BACKUP_DIR/.env"
set -a
# shellcheck disable=SC1091
source "$APP_DIR/.env"
set +a

if [[ -d "$APP_DIR/runtime_data" ]]; then
  tar -czf "$BACKUP_DIR/runtime_data.tgz" -C "$APP_DIR" runtime_data
fi
if [[ -d "$APP_DIR/private_receipts" ]]; then
  tar -czf "$BACKUP_DIR/private_receipts.tgz" -C "$APP_DIR" private_receipts
fi

DATABASE_URL_VALUE=${DATABASE_URL:-}
if [[ "$DATABASE_URL_VALUE" == postgresql+*://* ]]; then
  command -v pg_dump >/dev/null || { echo "required command missing: pg_dump" >&2; exit 2; }
  PG_URL=${DATABASE_URL_VALUE/postgresql+psycopg:/postgresql:}
  pg_dump --format=custom --no-owner --dbname="$PG_URL" --file="$BACKUP_DIR/postgresql.dump" 2>"$BACKUP_DIR/postgresql.error" || {
    echo "PostgreSQL backup failed; deployment was not switched" >&2
    exit 1
  }
elif [[ "$DATABASE_URL_VALUE" == postgresql://* ]]; then
  command -v pg_dump >/dev/null || { echo "required command missing: pg_dump" >&2; exit 2; }
  pg_dump --format=custom --no-owner --dbname="$DATABASE_URL_VALUE" --file="$BACKUP_DIR/postgresql.dump" 2>"$BACKUP_DIR/postgresql.error" || {
    echo "PostgreSQL backup failed; deployment was not switched" >&2
    exit 1
  }
elif [[ "$DATABASE_URL_VALUE" == sqlite:///* ]]; then
  SQLITE_PATH=${DATABASE_URL_VALUE#sqlite:///}
  [[ -f "$SQLITE_PATH" ]] && cp -a "$SQLITE_PATH" "$BACKUP_DIR/platform.local.db"
else
  echo "unsupported DATABASE_URL scheme; deployment was not switched" >&2
  exit 1
fi

PREVIOUS_RELEASE=""
link_runtime_assets() {
  local release="$1"
  ln -s "$APP_DIR/.env" "$release/.env"
  for directory in runtime_data private_receipts downloaded_images; do
    if [[ -d "$APP_DIR/$directory" ]]; then
      ln -s "$APP_DIR/$directory" "$release/$directory"
    fi
  done
  if [[ -d "$APP_DIR/apps/web/private_media" ]]; then
    mkdir -p "$release/apps/web"
    ln -s "$APP_DIR/apps/web/private_media" "$release/apps/web/private_media"
  fi
  for file in config.json users.jsonl messages.jsonl leads.jsonl share_cache.json property_image_cache.json; do
    if [[ -f "$APP_DIR/$file" ]]; then
      ln -s "$APP_DIR/$file" "$release/$file"
    fi
  done
}

if [[ -L "$APP_DIR/current" ]]; then
  PREVIOUS_RELEASE=$(readlink -f "$APP_DIR/current")
elif [[ -d "$APP_DIR/current" ]]; then
  PREVIOUS_RELEASE="$APP_DIR/releases/$STAMP-previous"
  mkdir -p "$PREVIOUS_RELEASE"
  rsync -a \
    --exclude='.env' --exclude='.venv/' --exclude='runtime_data/' \
    --exclude='private_receipts/' --exclude='downloaded_images/' \
    --exclude='apps/web/private_media/' "$APP_DIR/current/" "$PREVIOUS_RELEASE/"
  link_runtime_assets "$PREVIOUS_RELEASE"
elif [[ -d "$APP_DIR" ]]; then
  # First deployment from the historical in-place layout.
  PREVIOUS_RELEASE="$APP_DIR/releases/$STAMP-previous"
  mkdir -p "$PREVIOUS_RELEASE"
  rsync -a \
    --exclude='releases/' --exclude='current' --exclude='current.next' \
    --exclude='.env' --exclude='.venv/' --exclude='runtime_data/' \
    --exclude='private_receipts/' --exclude='downloaded_images/' \
    --exclude='apps/web/private_media/' "$APP_DIR/" "$PREVIOUS_RELEASE/"
  link_runtime_assets "$PREVIOUS_RELEASE"
fi
printf '%s\n' "$PREVIOUS_RELEASE" > "$BACKUP_DIR/previous_release"

mkdir -p "$RELEASE_DIR"
rsync -a "$SRC_DIR"/ "$RELEASE_DIR"/

# These links keep BASE_DIR-relative caches, receipts and legacy files stable.
link_runtime_assets "$RELEASE_DIR"
printf '%s\n' "$RELEASE_DIR" > "$BACKUP_DIR/new_release"

if [[ ! -x "$APP_DIR/.venv/bin/python" ]]; then
  python3 -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/python" -m pip install --disable-pip-version-check -r "$RELEASE_DIR/requirements.txt" >"$BACKUP_DIR/pip.log" 2>&1
PYTHONPATH="$RELEASE_DIR" "$APP_DIR/.venv/bin/python" -m compileall -q "$RELEASE_DIR/core" "$RELEASE_DIR/apps" "$RELEASE_DIR/bot" "$RELEASE_DIR/worker.py" "$RELEASE_DIR/reporter_worker.py" "$RELEASE_DIR/web_server.py"
(cd "$RELEASE_DIR" && "$APP_DIR/.venv/bin/python" -c 'from core.db import init_db; init_db()') >"$BACKUP_DIR/schema.log" 2>&1

if [[ -n "$PREVIOUS_RELEASE" && ! -d "$PREVIOUS_RELEASE" ]]; then
  echo "previous release path is unavailable" >&2
  exit 1
fi
ln -sfn "$RELEASE_DIR" "$APP_DIR/current.next"
mv -Tf "$APP_DIR/current.next" "$APP_DIR/current"

install -m 644 "$RELEASE_DIR/deploy/advisor24-web.service" "/etc/systemd/system/advisor24-web.service"
install -m 644 "$RELEASE_DIR/deploy/advisor24-worker.service" "/etc/systemd/system/advisor24-worker.service"
install -m 644 "$RELEASE_DIR/deploy/advisor24-reporter.service" "/etc/systemd/system/$REPORTER_SERVICE"
systemctl daemon-reload
systemctl enable "$WEB_SERVICE" "$WORKER_SERVICE" "$REPORTER_SERVICE" >/dev/null
systemctl restart "$WEB_SERVICE"

for attempt in {1..20}; do
  if curl --fail --silent --show-error http://127.0.0.1:8080/health >/dev/null; then
    break
  fi
  sleep 1
  if [[ "$attempt" == 20 ]]; then
    echo "web health check failed" >&2
    exit 1
  fi
done

systemctl restart "$WORKER_SERVICE"
systemctl restart "$REPORTER_SERVICE"
systemctl is-active --quiet "$WEB_SERVICE"
systemctl is-active --quiet "$WORKER_SERVICE"
systemctl is-active --quiet "$REPORTER_SERVICE"
WORKER_PID=$(systemctl show -p MainPID --value "$WORKER_SERVICE")
[[ "$WORKER_PID" =~ ^[1-9][0-9]*$ ]] || { echo "worker has no active main pid" >&2; exit 1; }

echo "DEPLOY OK"
echo "release=$RELEASE_DIR"
echo "backup=$BACKUP_DIR"
echo "web_health=ok"
echo "worker_service=active"
echo "reporter_service=active"
echo "worker_pid=$WORKER_PID"
echo "Reporter polling runs in its dedicated service; advisor runtimes are restored by the platform worker."
