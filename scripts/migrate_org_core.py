"""Explicitly install organization tables in the configured Advisor24 database."""
import argparse

from sqlalchemy import update
from sqlalchemy.orm import Session

from core.db import engine
from core.models import Owner
from core.org_core import ORG_ID, Organization, migrate_org_core


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind-owner", type=int, help="Independently verified Owner primary key")
    args = parser.parse_args()
    migrate_org_core(engine)
    if args.bind_owner is None:
        return
    with Session(engine) as db, db.begin():
        owner = db.get(Owner, args.bind_owner)
        if not owner or not owner.is_active or owner.role not in {"owner", "superadmin"}:
            parser.error("the specified active Owner account does not exist")
        bound = db.execute(update(Organization).where(
            Organization.id == ORG_ID,
            Organization.owner_id.is_(None) | (Organization.owner_id == owner.id),
        ).values(owner_id=owner.id))
        if bound.rowcount != 1:
            parser.error("organization already bound to a different owner")


if __name__ == "__main__":
    main()
