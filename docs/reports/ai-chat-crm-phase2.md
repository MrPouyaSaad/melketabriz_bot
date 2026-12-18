# AI Chat CRM — per-advisor ownership

The AI Chat bounded context remains in its dedicated SQLite database at
`AI_CHAT_DB_PATH`. It does not use or migrate Bale CRM storage. Platform data is read only:
the authenticated account and a verified `BaleBotIdentity` identify an advisor `Tenant`.

## Ownership and public entry

An authorized owner or superadmin provisions the service from `/panel/ai-chat`.
One service is allowed per owner account, assistant tenant, and verified Bale bot.
The service starts only when explicitly enabled and its public link is enabled.
There is no automatic subscription, team access, lead distribution, reassignment, or capacity.
Its random public link resolves a service record; public requests never supply
a trusted advisor ID. The platform compares the frozen tenant/bot/owner tuple against
its current directory for each public request. Ownership or verified bot drift fails closed.
Superadmins can inspect the service catalog; drifted records require explicit review.

Each link has its own cookie path. The transcript cookie is validated against the
service bound to the conversation, even if a browser sends it to another link manually.
Visitors, verified customer identities, requirements, leads, consent, activities and usage
are isolated by service ID. Owner reports and management routes recheck the platform
ownership mapping before accessing that namespace. Service and lead ownership are immutable.

## Migrations and preservation

`001_crm.sql` is the existing foundation. `002_service_ownership.sql` adds the service
registry and ownership constraints without changing or dropping old tables or rows.
The old assignment columns and team table remain historical only and are not used
by the new application. Before upgrading a quiesced SQLite backup, verify integrity
and run `python -m core.ai_chat_schema <backup.sqlite3> --inspect` to count legacy rows
without writing. Rehearse `python -m core.ai_chat_schema <copy.sqlite3>` separately.
The migrator reports the ambiguous counts before creating ownership tables.
It does not infer ownership from the legacy workspace, former assignee, or bot ID.

The local default database had three unscoped sessions and no Phase 2 CRM tables at
inspection. No migration was applied to it. A synthetic Phase 2 lead with an assignment
was also verified to remain intact and inaccessible through any new service. Legacy
transcripts are not automatically deleted or claimed by newly provisioned services.
A future import needs independently verified ownership and a reviewed reconciliation plan.
The platform's old generic public entry is no longer available. A standalone,
unmigrated local chat remains usable for development. Do not point pre-ownership
application code at a migrated database to roll back; rehearse a compatible rollback
on a copy and account for writes since the backup.

## Integration boundaries

- Trusted mobile/Bale verification, public consent/qualification, key provisioning and
  retention work are still pending. Internal callbacks use the service-bound session;
  the visitor credential grants no customer history. Recognizable Iranian mobile numbers
  are redacted from model-bound history, but the free-form transcript is not a PII vault.
- Reporter consumes a committed service, account owner ID, platform assistant ID/key,
  verified Bale bot ID, customer, conversation and lead reference. Future dispatch must
  revalidate the same owner and applicable consent. This phase sends nothing.
- Property retrieval still delegates to the existing source service. There is no inventory
  mutation or listing implementation in AI Chat.
- Usage totals are service-scoped; the existing experimental reservation cap is shared
  across the chat database and is not attached to live provider calls. Paid billing,
  provider verification, and migration/reconciliation of ambiguous records remain separate work.
