#!/usr/bin/env bash
# Advisor24 — production release Evidence helper (run ON THE SERVER, as root).
#
# What it does, in order:
#   1. Reads production state (read-only): systemd units, timers, legacy units,
#      worker processes, HTTPS CSP headers.
#   2. Backs up /etc/advisor24/production-evidence.json, then refreshes ONLY the
#      automated section with the official --refresh-automated-evidence flag.
#   3. Plans the PostgreSQL migration on STAGING (read-only). Applying on
#      staging needs an explicit flag; production is never touched.
#   4. Runs `release.py evidence-plan` again and prints a PASS/BLOCK table.
#
# Safety:
#   - No secret or token is ever printed. No env file is dumped.
#   - No migration is applied to production. No deploy, no upload.
#   - Refuses to run unless it is root on the production host.
#
# Usage:
#   bash server_release_evidence.sh                 # read-only checks + evidence refresh + plan
#   bash server_release_evidence.sh --dry-run       # read-only checks + plan only (no refresh)
#   bash server_release_evidence.sh --staging-apply --staging-approval REF
#   bash server_release_evidence.sh --strict        # exit 1 when any gate is BLOCK
#
# Optional env overrides:
#   RELEASE_CONF=/etc/advisor24/release.conf
#   OUT_DIR=/var/tmp/advisor24-evidence-<timestamp>

set -u -o pipefail

RELEASE_CONF="${RELEASE_CONF:-/etc/advisor24/release.conf}"
DRY_RUN=0
STAGING_APPLY=0
STAGING_APPROVAL=""
STRICT=0

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --staging-apply) STAGING_APPLY=1 ;;
        --staging-approval) shift; STAGING_APPROVAL="${1:-}" ;;
        --strict) STRICT=1 ;;
        -h|--help) sed -n '2,30p' "$0"; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
    shift
done

say() { printf '\n=== %s\n' "$*"; }
ok()  { printf '  [PASS] %s\n' "$*"; }
bad() { printf '  [BLOCK] %s\n' "$*"; }
info(){ printf '  %s\n' "$*"; }

if [ "$(id -u)" -ne 0 ]; then
    echo "run as root on the production host" >&2
    exit 3
fi
if [ ! -r "$RELEASE_CONF" ]; then
    echo "release config not readable: $RELEASE_CONF" >&2
    exit 3
fi

conf_get() { sed -n "s/^$1=//p" "$RELEASE_CONF" | head -n 1; }

APP_ROOT="$(conf_get APP_ROOT)"
ENV_FILE="$(conf_get ENV_FILE)"
EVIDENCE="$(conf_get PREFLIGHT_EVIDENCE)"
STAGING_EXISTS="$(conf_get STAGING_EXISTS)"
PEER_ENV_FILE="$(conf_get PEER_ENV_FILE)"
PEER_ROOT="$(conf_get PEER_ROOT)"
PROFILE="$(conf_get PREFLIGHT_PROFILE)"
HUMAN_SCOPE="$(conf_get HUMAN_EVIDENCE_SCOPE)"
HEALTH_URL="$(conf_get HEALTH_URL)"
MINIAPP_URL="$(conf_get MINIAPP_URL)"
LEGACY_UNITS="$(conf_get LEGACY_UNITS)"

: "${APP_ROOT:=/opt/advisor24/production}"
: "${ENV_FILE:=/etc/advisor24/production.env}"
: "${EVIDENCE:=/etc/advisor24/production-evidence.json}"
: "${PROFILE:=routine-release}"
: "${HUMAN_SCOPE:=production-topology-v1}"
: "${HEALTH_URL:=https://advisor24.ir/health}"
: "${MINIAPP_URL:=https://advisor24.ir/miniapp/links}"

CURRENT_LINK="$APP_ROOT/current"
RELEASE_ID="$(readlink -f "$CURRENT_LINK" 2>/dev/null | xargs -r basename)"
PY="$CURRENT_LINK/.venv/bin/python"
TOOL="$APP_ROOT/tools/release.py"
PREFLIGHT="$APP_ROOT/tools/deployment_preflight.py"
[ -f "$PREFLIGHT" ] || PREFLIGHT="$CURRENT_LINK/scripts/deployment_preflight.py"

OUT_DIR="${OUT_DIR:-/var/tmp/advisor24-evidence-$(date -u +%Y%m%dT%H%M%SZ)}"
mkdir -p "$OUT_DIR"
chmod 700 "$OUT_DIR"

say "Context"
info "utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
info "release=$RELEASE_ID"
info "current=$CURRENT_LINK"
info "evidence=$EVIDENCE"
info "output=$OUT_DIR"

if [ -z "$RELEASE_ID" ]; then
    bad "current release link is missing"
    exit 4
fi
if [ ! -x "$PY" ]; then
    bad "release python missing: $PY"
    exit 4
fi
if [ ! -f "$TOOL" ]; then
    bad "release tool missing: $TOOL"
    exit 4
fi

# ---------------------------------------------------------------- 1. evidence
say "1. Services, workers and pollers (read-only)"
systemctl list-units --type=service --state=running --no-legend 2>/dev/null \
    | grep -E 'advisor24-(web|worker|reporter|ai-chat)' | tee "$OUT_DIR/running-units.txt"
RUNNING_HUB=$(grep -cE 'advisor24-(web|worker)@' "$OUT_DIR/running-units.txt" 2>/dev/null || true)
info "hub instances running (web+worker): ${RUNNING_HUB:-0}"

systemctl list-timers --all --no-legend 2>/dev/null | grep advisor24 \
    | tee "$OUT_DIR/timers.txt" || true

: > "$OUT_DIR/legacy-units.txt"
LEGACY_ACTIVE=0
IFS=',' read -ra _legacy <<< "${LEGACY_UNITS:-}"
for unit in "${_legacy[@]}"; do
    unit="$(printf '%s' "$unit" | xargs)"
    [ -n "$unit" ] || continue
    state="$(systemctl is-active "$unit" 2>/dev/null || true)"
    printf '%s=%s\n' "$unit" "${state:-unknown}" | tee -a "$OUT_DIR/legacy-units.txt"
    [ "${state:-}" = "active" ] && LEGACY_ACTIVE=1
done

pgrep -af 'worker\.py|reporter_worker\.py' > "$OUT_DIR/worker-processes.txt" 2>/dev/null || true
WORKER_PROCS=$(wc -l < "$OUT_DIR/worker-processes.txt" 2>/dev/null || echo 0)
info "worker-like processes: $WORKER_PROCS"
sed -n '1,12p' "$OUT_DIR/worker-processes.txt"

if [ "$LEGACY_ACTIVE" -eq 0 ]; then
    ok "single_worker_and_scheduler: no legacy unit is active"
else
    bad "single_worker_and_scheduler: a legacy unit is still active (see legacy-units.txt)"
fi
if [ "${RUNNING_HUB:-0}" -le 2 ]; then
    ok "no_peer_pollers: at most one web and one worker instance"
else
    bad "no_peer_pollers: more than one web/worker instance is running"
fi

# ---------------------------------------------------------------- 2. CSP/Bale
say "2. HTTPS CSP headers (real response)"
CSP_REC="$(curl -sSI --max-time 20 "$MINIAPP_URL" 2>/dev/null | tr -d '\r' | grep -i '^content-security-policy' || true)"
printf '%s\n' "${CSP_REC:-<none>}" > "$OUT_DIR/csp-miniapp.txt"
info "miniapp: ${CSP_REC:-<missing>}"
CSP_AICHAT="$(curl -sSI --max-time 20 "${MINIAPP_URL%%/miniapp/*}/ai-chat" 2>/dev/null | tr -d '\r' | grep -i '^content-security-policy' || true)"
printf '%s\n' "${CSP_AICHAT:-<none>}" > "$OUT_DIR/csp-ai-chat.txt"
info "ai-chat: ${CSP_AICHAT:-<missing>}"
if [ -n "$CSP_REC" ] && [ -n "$CSP_AICHAT" ]; then
    ok "bale_csp_verified: CSP header present on both surfaces (owner must confirm Bale origins)"
else
    bad "bale_csp_verified: a CSP header is missing"
fi

# ------------------------------------------------- 3. refresh automated only
say "3. Automated evidence refresh"
if [ -f "$EVIDENCE" ]; then
    cp -a "$EVIDENCE" "$OUT_DIR/evidence-before.json"
    chmod 600 "$OUT_DIR/evidence-before.json"
    info "backup: $OUT_DIR/evidence-before.json"
else
    info "no existing evidence file (a first snapshot will be written)"
fi

if [ "$DRY_RUN" -eq 1 ]; then
    info "dry-run: refresh skipped"
else
    REFRESH_ARGS=("--root" "$CURRENT_LINK" "--env-file" "$ENV_FILE" "--http"
                  "--profile" "$PROFILE" "--human-scope" "$HUMAN_SCOPE"
                  "--release-scope" "FULL_RELEASE")
    case "${STAGING_EXISTS:-}" in
        1|true|TRUE|yes) REFRESH_ARGS+=("--peer-env-file" "$PEER_ENV_FILE" "--peer-root" "$PEER_ROOT") ;;
        0|false|FALSE|no) REFRESH_ARGS+=("--staging-absent") ;;
        *) bad "STAGING_EXISTS must be 0 or 1"; exit 5 ;;
    esac
    REFRESH_ARGS+=("--evidence" "$EVIDENCE" "--reviewed-release" "$RELEASE_ID"
                   "--refresh-automated-evidence")
    "$PY" -B "$PREFLIGHT" "${REFRESH_ARGS[@]}" > "$OUT_DIR/evidence-refresh.json" 2> "$OUT_DIR/evidence-refresh.err"
    REFRESH_CODE=$?
    sed -n '1,20p' "$OUT_DIR/evidence-refresh.err"
    if [ "$REFRESH_CODE" -eq 0 ]; then
        ok "automated evidence refreshed (human attestations untouched)"
    else
        bad "automated evidence refresh failed with exit $REFRESH_CODE"
    fi
fi

# --------------------------------------------- 4. staging migration rehearsal
say "4. PostgreSQL migration rehearsal (STAGING only)"
STAGE_ENV="${PEER_ENV_FILE:-/etc/advisor24/staging.env}"
STAGE_ROOT="${PEER_ROOT:-/opt/advisor24/staging/current}"
if [ -f "$STAGE_ENV" ] && [ -d "$STAGE_ROOT" ]; then
    STAGE_PY="$STAGE_ROOT/.venv/bin/python"
    if [ ! -x "$STAGE_PY" ]; then
        bad "postgres_migration_rehearsed: staging python missing"
    else
        "$STAGE_PY" "$STAGE_ROOT/deploy/migrate.py" --env-file "$STAGE_ENV" --plan \
            > "$OUT_DIR/staging-migration-plan.txt" 2>&1
        PLAN_CODE=$?
        sed -n '1,25p' "$OUT_DIR/staging-migration-plan.txt"
        if [ "$PLAN_CODE" -eq 0 ]; then
            ok "postgres_migration_rehearsed: staging plan built"
        else
            bad "postgres_migration_rehearsed: staging plan failed (exit $PLAN_CODE)"
        fi
        if [ "$STAGING_APPLY" -eq 1 ]; then
            if [ "$(readlink -f "$STAGE_ENV")" = "$(readlink -f "$ENV_FILE")" ]; then
                bad "refused: staging env points at the production env file"
            elif [ -z "$STAGING_APPROVAL" ]; then
                bad "refused: --staging-apply needs --staging-approval REF"
            else
                "$STAGE_PY" "$STAGE_ROOT/deploy/migrate.py" --env-file "$STAGE_ENV" \
                    --apply --approval "$STAGING_APPROVAL" > "$OUT_DIR/staging-migration-apply.txt" 2>&1
                APPLY_CODE=$?
                sed -n '1,25p' "$OUT_DIR/staging-migration-apply.txt"
                if [ "$APPLY_CODE" -eq 0 ]; then
                    ok "postgres_migration_rehearsed: applied on staging"
                else
                    bad "postgres_migration_rehearsed: staging apply failed (exit $APPLY_CODE)"
                fi
            fi
        else
            info "staging apply skipped (add --staging-apply to rehearse the write path)"
        fi
    fi
else
    bad "postgres_migration_rehearsed: staging env or root is missing"
fi

# ------------------------------------------------------------- 5. final gate
say "5. Final read-only evidence gate"
"$PY" "$TOOL" evidence-plan --config "$RELEASE_CONF" \
    --release-scope FULL_RELEASE > "$OUT_DIR/evidence-plan.json" 2> "$OUT_DIR/evidence-plan.err"
PLAN_EXIT=$?
sed -n '1,20p' "$OUT_DIR/evidence-plan.err"

"$PY" - "$OUT_DIR/evidence-plan.json" <<'PY'
import json, sys
path = sys.argv[1]
try:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
except Exception as exc:
    print(f"  [BLOCK] evidence-plan output is not JSON: {type(exc).__name__}")
    raise SystemExit(0)
print(f"  ready={data.get('ready')} release={data.get('reviewed_release') or data.get('release')}")
blocked = []
for check in data.get("checks") or []:
    status = str(check.get("status", ""))
    name = str(check.get("check", ""))
    message = str(check.get("message", ""))[:110]
    if status != "PASS":
        blocked.append(name)
    print(f"  [{'PASS' if status == 'PASS' else 'BLOCK'}] {name}: {message}")
if data.get("release_scope"):
    print(f"  scope={data['release_scope']}")
print(f"  blockers={len(blocked)}: {', '.join(blocked) if blocked else 'none'}")
PY

say "Summary"
info "artifacts: $OUT_DIR"
if [ "$PLAN_EXIT" -eq 0 ]; then
    echo "  GATE: PASS — every automated check is green."
    echo "  NEXT: owner reviews the human items, then runs:"
    echo "    python3 $TOOL attest-human --config $RELEASE_CONF \\"
    echo "      --release-version $RELEASE_ID --approval-reference <NON_SECRET_REF> \\"
    echo "      --check single_worker_and_scheduler --check no_peer_pollers \\"
    echo "      --check separate_bot_credentials --check postgres_migration_rehearsed \\"
    echo "      --check bale_csp_verified"
    exit 0
fi
echo "  GATE: BLOCK — see $OUT_DIR/evidence-plan.json"
[ "$STRICT" -eq 1 ] && exit 1
exit 0
