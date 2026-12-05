"""Bind an existing, explicitly selected synthetic CEO account; no credentials."""
import argparse
import os

from sqlalchemy import insert, select

from core.db import session_scope
from core.models import AdminAudit, Owner, Tenant
from core.org_core import ORG_ID, Organization
from core.org_hierarchy import members


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ceo-account-id", type=int, required=True)
    args = parser.parse_args()
    if (os.getenv("BOT_ENVIRONMENT") != "staging"
            or os.getenv("DATABASE_URL")
            != "postgresql+psycopg://advisor24_staging@127.0.0.1:55432/advisor24_staging"
            or os.getenv("PGPASSFILE") != "/etc/advisor24-staging/app.pgpass"):
        parser.error("Staging database and app passfile required")
    with session_scope() as db:
        db.execute(select(Organization.id).where(Organization.id == ORG_ID).with_for_update()).scalar_one()
        account = db.get(Owner, args.ceo_account_id)
        if (not account or not account.is_active or account.role != "dot_ceo"
                or account.username != "staging-dot-ceo"
                or db.scalar(select(Tenant.id).where(Tenant.owner_id == account.id).limit(1))):
            parser.error("Select an existing active Staging Dot CEO account")
        existing = db.execute(select(members).where(members.c.organization_id == ORG_ID,
                                                   members.c.kind == "ceo")).mappings().one_or_none()
        if existing and (existing["account_id"] != account.id or not existing["active"]):
            parser.error("An incompatible CEO binding already exists; no change made")
        if not existing:
            row = db.execute(insert(members).values(organization_id=ORG_ID, account_id=account.id,
                             display_name=account.display_name or "Staging CEO", kind="ceo", position="CEO")
                             .returning(members.c.id)).scalar_one()
            db.add(AdminAudit(owner_id=account.id, action="organization.ceo_bound", target=row))
    print("Staging CEO binding verified")


if __name__ == "__main__":
    main()
