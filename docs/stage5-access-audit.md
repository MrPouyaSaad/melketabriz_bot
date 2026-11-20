# Stage 5 — access and data audit

Date: 2026-11-19. Local authorization checks pass. Production/live Bale sign-off remains pending.

## Verified locally

- Exactly five enabled customer actions; the same five plus statistics/settings for the verified owner.
- Both roles reach all five customer entry flows; code/search entry, restart and navigation remain functional.
- Owner statistics are tenant-scoped received messages and callback updates, deduplicated by update identity. Derived button clicks are not counted again as interactions.
- Name/phone profile writes recheck the persisted verified sender mapping inside the service. Profile persistence, configuration reload and subsequent advertisement contact rendering are tested with synthetic data.
- Chat IDs never prove owner identity. Legacy config values no longer auto-create verified human identities.
- Mapping requires an active owner account, an observed sender/private chat in that bot and an explicit authenticated superadmin decision. Account selection, CSRF and changes are audited. Mapping never starts polling.
- Previous owners are denied after reassignment, even with stale runtime configuration.
- Web sessions recheck account existence, active state and current role. Web admin sessions do not confer Bale privileges.
- Central users merge only by Bale user ID; bot membership/chat/phone remain separate. Stored phones survive empty/unverified incoming values. Conflicting historical membership phones are preserved.
- User/event creation is conflict-safe on SQLite/PostgreSQL. Concurrency was executed on temporary SQLite databases; PostgreSQL execution was not performed.
- Startup/import backfill is additive and repeatable, not a full-table mutation on every GET.
- Search, environment/bot filters, SQL pagination, central user details and bounded history are available in the existing private panel.
- Phone/history/configuration reads are authenticated and audited; private responses use no-store. Raw or encrypted saved bot tokens are absent from rendered pages/API results under test.

## Tests actually run

```powershell
.\.venv\Scripts\python.exe scripts/smoke_stage5_access.py
.\.venv\Scripts\python.exe scripts/run_stage5_regressions.py
```

- 18 focused checks passed. Database, user files and configuration fixtures are in a temporary directory.
- 10 existing smoke suites passed: owner features, advisor bot regressions, advisor contact, property message regressions, admin bots, runtime worker, runtime recovery, runtime policy, bot profiles and search-link filters.
- Python syntax checks and editor diagnostics passed for changed code.
- Browser tests ran against the real FastAPI app at temporary localhost port 8097, with synthetic accounts/data: login, user search, next-page navigation, multi-bot details, owner mapping save, invalid mapping rejection/preservation, and anonymous/non-superadmin denial.
- Browser observations: anonymous central data access returned 401; non-superadmin central users, another bot's details/users and central user details returned 403.
- No production database reset, customer message, SMS, reporter send, operational polling restart or production deployment was performed.

## Routes

- `/admin/users`: central search/filter/pagination.
- `/admin/users/{bale_user_id}`: profile, separate bot/chat associations and paginated history.
- `/api/admin/users` and `/api/admin/users/{bale_user_id}`: the same authorized data.
- `/admin/bots/{bot_id}#users`: existing tenant-specific users.
- `/admin/bots/{bot_id}#bot-contact`: advisor profile and verified owner mapping/account selection.

## Live readiness blocker

Read-only inspection of the current local database found tokens present for `test_bot` and `tenant_001`, but no assigned owner account, configured `bale_owner_id`, or verified `BaleOwnerIdentity`. No names, phones, IDs or secret values were printed by that check.

Before live owner verification:

1. Deploy/restart the updated web and worker through the existing controlled procedure; operational services were not changed by this audit.
2. Assign a real active owner account. The existing `scripts/create_admin.py` supports owner accounts without `--superadmin`; do not reuse synthetic smoke accounts.
3. Have the actual owner send `/start` privately to the test advisor bot. Confirm the sender in that bot's users; do not infer user ID from chat ID or phone.
4. In the bot contact section, select the real account and confirm the observed Bale user mapping. Optional chat input must match the observed private chat.
5. Verify the five/seven menus and name/phone editing in real Bale, then repeat controlled checks for production.

Automatic deletion of historical user data is not enabled; retention/deletion policy and permission to send future SMS/reporter notifications remain separate work. No future messaging integration was enabled.

## Files changed in this stage

- `core/user_directory.py`: shared safe directory queries/backfill and ID-separated history matching.
- `core/migration.py`: central backfill after historical import.
- `bot/owner_features.py`: verified identity authorization, protected profile writes and database statistics.
- `bot/user_registry.py`: concurrent canonical/membership upserts, preserved phones, event deduplication.
- `bot/handler.py`: registry update before legacy throttle, protected settings/global navigation, owner-only lead replies.
- `bot/callbacks.py`: trusted sender registry/interaction capture.
- `bot/keyboards.py`: deduplicate enabled configured actions without enabling historical features.
- `bot/leads.py`: stop printing names/phone numbers in lead logs.
- `apps/web/main.py`: current-session validation, audited directory pages/APIs, observed owner mapping and private response headers.
- `apps/web/templates/admin_users.html`, `admin_user_detail.html`: existing central user section list/details.
- `apps/web/templates/bot_detail.html`: owner account/mapping controls and clear readiness state.
- `scripts/smoke_stage5_access.py`, `run_stage5_regressions.py`: isolated acceptance/regression checks.
- `scripts/smoke_admin_bots.py`: verify production/test filtered lists separately.
- `scripts/smoke_owner_features.py`: retain legacy file inspection test, use the dedicated file-stat helper.

No link-builder, Share API, advertisement formatter, sales-bot or payment implementation was modified in this stage.
