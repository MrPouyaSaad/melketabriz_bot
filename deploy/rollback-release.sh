#!/usr/bin/env bash
set -Eeuo pipefail

# New reviewed rollback entry point. deploy/rollback.sh remains intentionally
# blocked because its historical DB restore order was unsafe.
CONFIG=${1:-/etc/advisor24/release.conf}
BACKUP=${2:?usage: rollback-release.sh /etc/advisor24/release.conf /var/backups/advisor24/TIMESTAMP}
exec python3 /opt/advisor24/production/tools/release.py rollback --config "$CONFIG" --backup "$BACKUP"
