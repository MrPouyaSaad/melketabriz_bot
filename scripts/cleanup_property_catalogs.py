"""Remove only expired Phase-4 catalogs. Dry-run unless --execute is given."""
import argparse
import re
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select
from core.db import session_scope
from core.models import PropertyCatalog
from core.property_catalog import STORAGE, aware, file_path, now


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    with session_scope() as db:
        records = db.scalars(select(PropertyCatalog)).all()
        known = {row.id for row in records}
        expired = [row for row in records if aware(row.expires_at) <= now()]
        for row in expired:
            if args.execute:
                file_path(row.id).unlink(missing_ok=True)
                db.delete(row)
        orphaned = [path for path in STORAGE.glob("*.pdf") if re.fullmatch(r"[0-9a-f]{32}\.pdf", path.name)
                    and path.stem not in known and path.stat().st_mtime < (now() - timedelta(hours=24)).timestamp()]
        if args.execute:
            for path in orphaned:
                path.unlink()
    print(f"CATALOG_CLEANUP: expired={len(expired)} orphaned={len(orphaned)} executed={args.execute}")


if __name__ == "__main__":
    main()
