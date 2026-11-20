from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.db import init_db, session_scope
from core.models import Owner
from core.security import hash_password


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the first platform owner.")
    parser.add_argument("username")
    parser.add_argument("password")
    parser.add_argument("--superadmin", action="store_true")
    parser.add_argument("--name", default="")
    args = parser.parse_args()
    if len(args.password) < 12:
        raise SystemExit("password must contain at least 12 characters")
    init_db()
    with session_scope() as db:
        if db.query(Owner).filter_by(username=args.username).first():
            raise SystemExit("username already exists")
        db.add(Owner(username=args.username, display_name=args.name, password_hash=hash_password(args.password), role="superadmin" if args.superadmin else "owner"))
    print("owner created")


if __name__ == "__main__":
    main()
