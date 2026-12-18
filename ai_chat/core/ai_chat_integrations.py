"""Read-only directory and inventory boundary for AI Chat management."""
from sqlalchemy import select

from core.models import BaleBotIdentity, Owner, Tenant


def dedicated_assistants():
    return (select(Tenant, BaleBotIdentity.bale_bot_id)
            .join(Owner, Owner.id == Tenant.owner_id)
            .join(BaleBotIdentity, BaleBotIdentity.tenant_id == Tenant.id)
            .where(Tenant.bot_type == "advisor", Tenant.status != "archived",
                   Owner.is_active.is_(True), BaleBotIdentity.bale_bot_id != ""))


def owns_service(assistant, bale_bot_id, service):
    return (assistant.id, assistant.bot_id, assistant.owner_id, bale_bot_id) == (
        service["assistant_id"], service["assistant_bot_id"], service["owner_id"], service["bale_bot_id"]
    )


def search_inventory(authorized_bot_id, filters, *, page=1, page_size=12):
    """No inventory mutations; the shared adapter can refresh its own cache."""
    from core.property_selection import select_filters

    return select_filters(authorized_bot_id, filters, page=page, page_size=page_size)
