# Advisor24 — Property Details & Performance Critical Fix Report

Date: 2026-12-11 · Local only (`http://127.0.0.1:8000/ai-chat`) · No deploy · Approved design preserved (compact header evolution only).

## 1. Changed files

- `core/property_engine/normalizer.py` — `_absolute` now path-encodes (spaces/non-ASCII) and passes `data:`/`blob:` through; already-absolute URLs never re-prefixed.
- `core/property_selection.py` — `SelectedProperty` gains aligned `images`/`thumbnails` tuples (additive, defaulted); builder absolutizes media once (original from `image`, thumbnail from `thumbnail`, CDN `images/`→`thumbnail/` derivation only as last fallback); `primary_image` absolutized.
- `apps/web/central_customer_routes.py` — `_row_dict` carries title/media/direction/total_floors/year/price_per_meter/description from the already-fetched verification row. Verification behavior unchanged.
- `apps/web/central_conversation.py` — `_build_card_assets` is now a synchronous, network-free mapping (candidate → card); `_build_ui_card` falls back to candidate title/media/description and absolutizes relative media instead of dropping non-`https://` originals.
- `apps/web/ai_chat_routes.py` — new lazy details endpoint `GET /ai-chat/organization/cards/{code}/details` (+ non-organization alias): session-ownership check (code must have been sent to this conversation), 120s TTL cache (published only; expired/unpublished → 404, never cached), in-flight dedupe per code, hidden prices preserved via existing normalizer rules. `CARD_PUBLIC_FIELDS` += `direction`, `total_floors`.
- `core/filing_review.py` — `clean_display_items` canonical dedupe for the rooms field (`rooms`/`room_whole`/… and «تعداد اتاق»/«تعداد خواب» render once).
- `apps/web/templates/ai_chat.html` — compact header (title/subtitle/key-chips/prominent price, close button unchanged), «در یک نگاه» section removed, «مشخصات ملک» heading, details skeletons + error/retry box, cache `20261211-critical-v13`.
- `apps/web/static/js/ai-chat.js` — central `faDigits` display formatter (applied to titles, prices, facts, chips, card text; state stays numeric); canonical fact dedupe in JS too; header fill + key chips; slide wrappers with per-slide shimmer/error/Retry and eager Originals; dialog opens instantly from the lightweight card, then lazy-fetches details (client cache + in-flight dedupe + race token), progressive fill, error + Retry; card thumbnail shimmer.
- `apps/web/static/css/ai-chat.css` — slide-wrapper boxes + positioning reset, shimmer keyframes/skeletons (reduced-motion safe), compact header, key chips, details-error box, card-media loading shimmer; highlights CSS removed.
- Tests: `scripts/test_card_asset_loading.py` rewritten (zero-call architecture), `scripts/test_ai_chat_scripted_ui.py` (details-endpoint fixture, Persian-digit title, distinct images).

## 2. Root cause — main images blank after first

Three compounding defects (API actually contained the images; thumbnails worked):

1. **CSS specificity (decisive):** legacy `.photo-stage img{position:absolute;inset:0}` (0,1,1) beat the hotfix `.pd-slide-img` (0,1,0). Every slide `<img>` was therefore absolutely stacked at the track origin instead of being a flex item; the whole stack moved as one block under `translateX`, so index ≥1 showed empty stage while dots/thumbs (state-driven) looked correct.
2. **Lazy off-screen slides:** non-active slides used `loading=lazy`; inside an `overflow:hidden` track they are off-viewport and may never be fetched → blank even with correct layout.
3. **Relative originals dropped:** `_build_ui_card` accepted only `https://` image URLs; relative provider paths (`images/61934/a.webp`) were discarded whenever the per-card Info lookup (which absolutized via `_public_images`) didn't mask it.

Fixes: slide = wrapper flex item (`position:relative` reset at 0,3,0), img in-flow `object-fit:contain`; all Originals eager; absolutize-once with path encoding at selection/card/DTO layers; thumbnails used only for cards/thumb strip; Original (`image` field) used for gallery + fullscreen; per-slide shimmer until `load`, isolated error + Retry (max 2), never reported loaded on error.

## 3. Root cause — reversed gallery motion (perceived)

Motion model (now explicit and tested): track `direction:ltr`, slides laid out left→right `0,W,2W…`, single transform `translateX(-index·100% + dx)`.

- **Next** (left button / `ArrowLeft` / swipe-left): track moves **left** — current image exits toward the left (same side as the pressed arrow), next enters from the right edge moving leftward.
- **Prev** (right button / `ArrowRight` / swipe-right): exact mirror.

Mid-animation sampling in the harness proves it: next → incoming slide center starts right of stage center and decreases (1769→1017px); prev → starts left and increases (217→992px). The owner's perceived reversal was defect §2.1: the stacked block slid as one while index/dots/thumbs advanced separately. Single active-index source (`lightboxIndex`) drives track, dots, thumbs, arrows; no transition re-triggers on state writes (transition exists only on the track during programmatic slides).

## 4. Loading architecture — before / after

**Before:** search → per-card `lookup_filing_property(Info-by-code)` **+** Share-template fetch (12s/10s budgets, semaphore) → fallback gallery scrape. Title/media/specs for cards depended on 2 extra upstream calls per card.

**After:**
- Stage 1 (list/cards): Unified Engine search + ranking unchanged; `candidate_properties` stage-2 detailed verification fetch **retained** (documented dependency: hard-filter correctness — summary rows alone are not proof filters were applied; removing it would change verified behavior). Those same rows now also supply title/media/short specs, so card rendering makes **zero** additional detail requests. No `details[]`/long descriptions/Original downloads for list rendering.
- Stage 2 (dialog): modal opens immediately (card data + shimmer) → `GET …/cards/{code}/details` (Info-by-code via existing engine path, normalized) → sections fill progressively; gallery Originals load with per-slide shimmer.
- Stage 3 (cache): server TTL 120s + in-flight dedupe (published only); client per-code promise cache (reopen = 0 requests). Expired/unpublished → 404, never cached; session-ownership is checked before cache hits; hidden prices stay hidden.

Pyramid `6→4→2→≤2`, Like/Visit/CRM/hard filters/pagination/recommendation feedback untouched (regression suites green, Like/Visit browser-proven).

## 5. Performance (measured, simulated-latency labeled)

| Metric | Before | After |
|---|---|---|
| Detail requests to render 6 cards | **12** (2.0/card: Info + Share) | **0** |
| Card-build elapsed @600ms simulated upstream | 0.842s (parallel, bounded by 12s timeout worst-case) | 0.043s |
| Modal open → visible (1.2s delayed details) | n/a (dialog waited for stored DTO) | **0.10s** (shimmer immediate) |
| Click → full details applied (1.2s delay) | — | 1.38–1.45s (≈ delay bound; fetch starts at open) |
| Reopen same property | re-read stored DTO | **0 new requests** (client+server cache) |

Real-network timings: **NOT RUN** (sandbox upstream blocked) — owner smoke below.

## 6. Tests — PASS / FAIL / NOT RUN

- Chromium critical harness (`shots_critical.py`): **38/38 PASS** — zero detail requests for list; instant modal + shimmer under 1.2s delay; compact header (`آپارتمان ۱۳۴ متری در ولیعصر`, key chips `[۱۳۴ متر, طبقه ۳, ۳ خواب, موقعیت جنوبی]`, prominent price); «در یک نگاه» absent; rooms deduped (تعداد اتاق ×1, no تعداد خواب); facts complete; zero Latin digits in header/facts/price; **pixel-proven** correct Original per index (red/green/blue centers exact); direction sampling both ways; **20/20 moves consistent** (arrows/dots/thumbs/keyboard/swipe: dot == thumb == centered loaded slide); fullscreen same Original + close/Escape index preservation; broken-slide isolation + Retry recovery; Like/Visit real backend; mobile 393/320 no overflow, CTAs visible, images shown; 0 console errors.
- Unit regression: **116 OK** (engine, consumers, DTO, card assets rewritten, conversation state, recommendation, ai-chat flow, share, citywide) + **19 OK** (central customer, contact route, visit groups) + scripted-UI suite **OK**. `node --check` EXIT 0, `py_compile` EXIT 0.
- **NOT RUN:** live properties `61934/43016/19771/62191` against real CDN (sandbox network blocked — fixtures + pixel proof used instead); mobile fullscreen screenshot this round (desktop fullscreen proven; mobile dialog/navigation proven); physical-device touch (Chromium pointer/touch simulation proven).
- FAIL: 0.

## 7. Screenshots

`D:\AnimationStudio\Temp\kilo\critical-shots\`: `01-desktop-shimmer.png` (skeleton under slow details), `02-desktop-dialog.png` (compact header + facts + gallery), `03-mobile-393-dialog.png`, `03-mobile-320-dialog.png`. (Captured locally; pixel assertions above are numeric, screenshots are for owner visual check.)

## 8. Local run state

Restart local server to load changes (template cache `20261211-critical-v13`), then `http://127.0.0.1:8000/ai-chat`. No deploy, no service/secret changes made.

## 9. Remaining issues

- Live CDN verification pending owner run (all four sample codes + one ≥13-image property for windowed dots).
- Card thumbnails for rows where the verification fetch failed fall back to summary-row `primary_image` only (single image) until details are opened.
- Share-template rich card text no longer fetched for list cards (by design — zero-call goal); card text now derives from list/verification data.

## 10. Owner retest verdict

**READY WITH CONDITIONS** — conditions: owner local retest opening `61934` (apartment), `43016` (house), `19771` (shop), `62191` (land): confirm every Original displays (navigate all images + fullscreen), header/specs look right, and list appears fast with no per-card detail waits. No deploy performed.
