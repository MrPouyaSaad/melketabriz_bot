"""Trusted local operator CLI. Never contacts Bale or starts a worker.

Set DATABASE_URL explicitly. Steps: issue -> private /platform_enroll TOKEN on
the specified bot -> list proof receipt -> approve receipt before 10min expiry.
Issue/proof alone never grants authority. Store the printed token securely.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    commands = result.add_subparsers(dest="command", required=True)
    issue = commands.add_parser("issue", help="Issue private one-time identity proof, without granting access")
    issue.add_argument("--source-bot", required=True)
    issue.add_argument("--bale-user-id", required=True)
    approve = commands.add_parser("approve", help="Explicitly approve an authenticated Bale proof receipt")
    approve.add_argument("--receipt", required=True)
    revoke = commands.add_parser("revoke", help="Revoke Bale registry and cancel pending enrollments")
    revoke.add_argument("--bale-user-id", required=True)
    for sub in (issue, approve, revoke):
        sub.add_argument("--operator", required=True, help="Local operator identifier for audit")
        sub.add_argument("--reason", required=True, help="Reason for this privileged change")
    commands.add_parser("list", help="Read sanitized registry and pending proof receipts")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    if not os.environ.get("DATABASE_URL", "").strip():
        raise SystemExit("Set DATABASE_URL explicitly; refusing implicit local/production database selection")
    from sqlalchemy import inspect, select
    from core.db import engine, session_scope
    from core.models import PlatformAdministrator, PlatformAdminEnrollment
    from core import platform_admin as registry
    try:
        with session_scope() as db:
            schema = inspect(db.connection())
            if not all(schema.has_table(name) for name in ("platform_administrators", "platform_admin_enrollments", "management_challenges", "admin_audits")):
                raise ValueError("Required schema missing; operator must review and run migrate_platform_admin.py --apply first")
            if args.command == "issue":
                token = registry.issue_enrollment(db, source_bot_id=args.source_bot,
                    bale_user_id=args.bale_user_id, operator=args.operator, reason=args.reason)
                output = {"status":"awaiting_private_bale_proof", "source_bot_id":args.source_bot,
                          "bale_user_id":args.bale_user_id, "private_command":"/platform_enroll " + token,
                          "expires_minutes":10, "grants_access":False}
            elif args.command == "approve":
                row = registry.approve_enrollment(db, receipt=args.receipt, operator=args.operator, reason=args.reason)
                output = {"status":"active", "bale_user_id":row.bale_user_id}
            elif args.command == "revoke":
                registry.revoke(db, bale_user_id=args.bale_user_id, operator=args.operator, reason=args.reason)
                output = {"status":"revoked", "bale_user_id":args.bale_user_id}
            else:
                rows = db.scalars(select(PlatformAdministrator).order_by(PlatformAdministrator.bale_user_id)).all()
                proofs = db.scalars(select(PlatformAdminEnrollment).where(
                    PlatformAdminEnrollment.approved_at.is_(None), PlatformAdminEnrollment.cancelled_at.is_(None)
                ).order_by(PlatformAdminEnrollment.proved_at)).all()
                output = {"administrators":[{"bale_user_id":row.bale_user_id,"status":row.status,
                    "verified_at":row.verified_at.isoformat(),"approved_at":row.approved_at.isoformat(),
                    "revoked_at":row.revoked_at.isoformat() if row.revoked_at else None} for row in rows],
                    "pending_proofs":[{"receipt":row.token_hash,"bale_user_id":row.bale_user_id,
                    "source_bot_id":row.source_bot_id,"proved_at":row.proved_at.isoformat()} for row in proofs]}
        # Print only after the transaction successfully commits. Tokens never enter audit.
        print(json.dumps(output, ensure_ascii=True, indent=2))
        return 0
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception:
        # Database exception strings may embed connection credentials or query parameters.
        print("Platform admin command failed; verify explicit database, schema and operator inputs", file=sys.stderr)
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
