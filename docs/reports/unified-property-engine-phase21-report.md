# Advisor24 Unified Property Search & Intelligence Engine — Phase 21 Report

Date: 2026-12-11. Scope: code-complete integration into Bale Bot, MCP, and AI Chat
without breaking existing contracts. **No production deploy, restart, migration, or
secret change was performed.**

## 1. What was built

Unified engine package `core/property_engine/` (models, data-driven category
registry, normalizer, provider, engine facade) with:

- Public details via `GET /api/apu/properties/info/by-code/{code}` only.
  The ARM consultant endpoint (`/api/apm/...`) is never used (verified by grep:
  the only `/apm/` occurrence is a docstring stating it is not used).
- Independent `building_type` / `property_type` / `trade_type` dimensions.
- Dynamic `details[]` attributes preserved verbatim (incl. inputs-only fields in
  `extra_inputs`); amenities only when present; contradictions recorded, never
  auto-fixed; price-per-meter derived only for SALE; `hidePrice` nulls price.
- Media: `image` + `thumbnail` on `cdn.obizim.ir`, deduped, no logo/realtor media.
- Hard filtering (trade, region, budget, area, validity, tenant, publication)
  plus explainable soft ranking; multi-category fan-out with dedupe and
  post-filter refill pagination.
- Details chain: Info → exact-code List → Share-text only, with 120s TTL cache,
  per-key lock, and no Share call on a successful Info hit.
- Retry policy: timeout/network/429/5xx/invalid-JSON only, max 2 attempts;
  400/404 never blindly retried (Share-400 isolation verified by test).
- Feature flag `ADVISOR24_UNIFIED_PROPERTY_ENGINE` (default on). Flag off
  restores every consumer's legacy path (tested).

Consumers keep their own contracts: Bale (`bot/api_client.py`, `bot/flows/search.py`),
MCP published catalog (`property_mcp_impl/published_catalog.py`), AI Chat
(`core/filing_review.py`, card payloads). AI Chat pyramid (6→4→2→≤2), stage
tokens, Like/Visit independence, and Dialog/Gallery UI are unchanged.

## 2. Land support (this session)

- Registry: `land_residential` is now `provider_supported=True` with provider
  property-type name «زمین یا ملک کلنگی» and building-type «مسکونی». Evidence:
  owner-verified Info sample `62191` plus the legacy generic search branch in
  `bot/flows/search.py`. Live List variants are still probed by the smoke script;
  engine post-filtering drops any non-land rows. Commercial/industrial land,
  office, villa, shed etc. remain registered but unsupported.
- Bale: `build_api_params` delegates `land_residential` to the engine.
- AI Chat: `candidate_properties` (`apps/web/central_customer_routes.py`) is
  registry-driven for `land` (provider name taken from the registry; Office still
  returns 422 manual review), and the blanket Land rejection in
  `scripted_search_page` (`apps/web/central_conversation.py`) now checks
  `is_provider_supported("land_residential")`. Office/Commercial remain manual.
- Fixture `62191` asserts space 672, plot width (`x_unit`) 25, build percent 60,
  position شمال‌شرقی, deed شش‌دانگ.

## 3. MCP entry-point classification (this session)

- Canonical property MCP: `property_mcp_impl/main.py`. Published-catalog tools
  (`search_properties`, `get_property_share_details`) are engine-routed with
  legacy fallback; legacy `_call` tools become engine-backed when the deployed
  `property-test` service (which uses this repo's `apps/web/property_api_routes.py`)
  is next deployed — not done here.
- `area_options` (area metadata, not property search) remains a direct metadata
  path — documented exception; the engine has no area-metadata method.
- Root `mcp_main.py` / `mcp_main2.py`: historical standalone prototypes,
  not referenced by deployed code. `chk6.py` / `chk8.py`: 3-line debug probes.
  `fixauth.py` / `fixauth2.py`: one-off patch scripts for the server path
  `/opt/advisor24/property-mcp/main.py`. None are servers to route.
- `scripts/org_mcp.py`: separate Organization MCP (missions/staging); out of
  engine scope by design.

## 4. Verification (all with `.venv\Scripts\python.exe`, Python 3.13.5)

| Suite | Result |
|---|---|
| `scripts.test_unified_property_engine` | 27 tests OK |
| `scripts.test_unified_engine_consumers` (new) | 11 tests OK |
| Recommendation + AI Chat flow + Share + card assets + citywide | 56 tests OK |
| MCP published + org MCP + central customer + lookup API + filing catalog | 35 tests OK |
| `py_compile` on changed modules | EXIT 0 |

The earlier `test_mcp_share_details_info_first` `front_length` failure no longer
reproduces (passes in-suite and isolated). New consumer tests cover: Bale legacy
shape via `_try_info_property`, MCP search contract preservation + disabled
fallback, AI Chat info-first specs with thumbnails/dynamic details and zero Share
calls, Land registry gating + Office manual review, feature-flag rollback
(singleton reset + legacy Bale params), and Share-400 isolation.

Performance (from prior controlled harness, unchanged this session): asset
building A 1.88s→1.48s (−21%, −33% upstream calls), B 7.12s→1.42s (−80%),
24/24 cards and images in both.

## 5. Live validation — BLOCKED, owner action required

`scripts/smoke_unified_engine_live.py` was re-run this session: all four Info
codes (`61934`, `43016`, `19771`, `62191`) and the Land list probes returned
`ReadTimeout` from this sandbox. **Mock evidence is not Live evidence.** The
owner must run, on a machine that can reach `arus-api.melketabriz.ir`:

```
.venv\Scripts\python.exe scripts/smoke_unified_engine_live.py
```

and confirm per code: HTTP status, `propertyType`/`buildingType`/`tradeType`,
publication flags, image/thumbnail counts, dynamic-detail counts, descriptions,
and Land list variant behaviour (`land_exact` / `land_short` / `land_none`).
If `land_exact` (with building-type «مسکونی») returns empty while another variant
returns rows, flip the registry building-type accordingly before deploy.

## 6. Rollback / migration note

No schema migration. Rollback = set `ADVISOR24_UNIFIED_PROPERTY_ENGINE=0` and
restart the affected service, or revert the additive consumer changes. Legacy
paths remain in code behind each adapter.

## 7. Production readiness verdict

**Code-complete and regression-green; NOT yet production-live-verified.**
Deploy only after (a) owner live-smoke passes for all four codes + Land variants,
(b) Share-400 cessation is rechecked in `app_logs` (`category='source.share'`)
after restart, and (c) owner approval. No deploy was performed in this session.
