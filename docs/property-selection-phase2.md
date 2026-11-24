# Phase 2: property-selection compatibility inventory

This inventory was recorded before adding the selection engine. It describes the current code surface, not proof that every path is live in production. The working tree already contained uncommitted Owner/Reporter/feature-flag changes; they are outside this phase and must remain untouched.

| Existing feature / workflow | Current dependency and state to preserve |
| --- | --- |
| Customer start and main menu | `bot/flows/start.py`, `bot/handler.py`, `bot/keyboards.py`, `bot/config_loader.py`; existing five-action menu and owner-only controls |
| Property search and budget/area filters | `bot/flows/search.py:build_api_params`, `bot/api_client.py:fetch_properties`, `bot/areas.py`, `bot/state.py`; source ordering and pagination |
| Advertisement-code lookup | `bot/flows/code.py`, `bot/api_client.py:fetch_property_by_code`; published-listing and unavailable-source distinctions |
| Property messages, prices, links, media | `bot/formatting.py`, `bot/money.py`, `bot/images.py`, `bot/send.py`, `bot/share_api.py`; no change to output or delivery |
| Share/deep links | `bot/share_links.py`, `core/models.py:BotSearchLink`, `core/search_link_cache.py`; saved codes/filters, ownership, expiration, URL and cache snapshots |
| Link refresh | `core/search_link_refresh.py`, `scripts/refresh_search_link_cache.py`, `deploy/advisor24-link-refresh.*`; leases, atomic generations and timer |
| Visit and consultation | `bot/flows/visit.py`, `bot/flows/handoff.py`, `bot/leads.py`, `core/models.py:Lead`; customer state and reports |
| Story generation | `bot/flows/story.py`, `bot/callbacks.py`; existing `story_` callback and feature guard |
| Owner menu and bot analytics | `bot/owner_features.py`, `bot/analytics.py`, `core/user_directory.py`; verified owner and tenant scoping |
| Central reporter and recipients | `core/reporter.py`, `bot/reporter_handler.py`, `core/models.py:ReporterBot` and recipient models; delivery idempotency and subscriptions |
| Sales/activation bot | `bot/sales_bot.py`, `bot/flows/sale.py`, sales models in `core/models.py`; separate from advisor selection |
| Web dashboard, bot/owner admin | `apps/web/main.py`, `apps/web/templates/`, `apps/web/static/`; existing authentication, CSRF and role checks |
| Plans, orders, subscriptions, receipts | `core/models.py` and `apps/web/main.py`; no schema or state changes in this phase |
| Tenant source and property cache | `core/property_sources.py`, `core/models.py:PropertyCache`, `bot/api_client.py`; bot/source/environment-scoped TTL cache |
| Runtime and polling | `core/runtime.py`, `bot/main.py`, `deploy/advisor24-worker.service`; no new worker or polling path |
| Per-bot feature flags | `core/feature_flags.py`, `core/models.py:TenantFeature`; no toggle changes in this phase |
| Export helpers | `bot/pdf_export.py`, `bot/html_export.py`, `bot/word_export.py`; no new export behavior in this phase |

The selection engine will add a new internal service only. It will use the existing source adapter, filter mapper, cache and saved-link snapshot reader. It will not persist a selection, change existing cache formats or create a database migration.

## Baseline and after-change verification

Results are recorded in the final compatibility report for the exact same commands before and after the change. All tests run with temporary databases and mocked external services where their scripts provide them; scripts without their own database setup are launched with a temporary `DATABASE_URL`.
