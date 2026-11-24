"""Read-only by default. --apply adds two empty platform registry tables only.

Requires explicit DATABASE_URL and existing tenants, management_challenges and
admin_audits. Never enrolls identities, modifies tenants, or drops data. Backup
first; rollback application code while preserving these additive tables/audit.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Create empty additive tables on the explicitly selected database")
    args = parser.parse_args(argv)
    if not os.environ.get("DATABASE_URL", "").strip():
        raise SystemExit("Set DATABASE_URL explicitly; refusing implicit database selection")
    from sqlalchemy import inspect
    from core.db import engine
    from core.models import PlatformAdminEnrollment, PlatformAdministrator
    try:
        with engine.begin() as connection:
            schema = inspect(connection)
            required = ("tenants", "management_challenges", "admin_audits")
            missing = [name for name in required if not schema.has_table(name)]
            if missing:
                print("Prerequisite schema missing: " + ", ".join(missing))
                return 2
            models = (PlatformAdminEnrollment, PlatformAdministrator)
            pending = [model.__tablename__ for model in models if not schema.has_table(model.__tablename__)]
            print("Pending additive tables: " + (", ".join(pending) or "none"))
            if args.apply:
                for model in models:
                    model.__table__.create(connection, checkfirst=True)
                print("Platform admin schema ready; no identity enrolled or customer row changed")
                return 0
            print("Read-only check; review backup then explicitly use --apply to migrate")
            return 1 if pending else 0
    except Exception:
        print("Platform admin schema check failed; verify selected database and connection", file=sys.stderr)
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
