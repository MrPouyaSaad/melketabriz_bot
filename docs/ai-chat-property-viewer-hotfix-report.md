# Advisor24 AI Chat Property Viewer — UX Hotfix Report

Date: 2026-12-11 · Scope: local acceptance only (`http://127.0.0.1:8000/ai-chat`) · No deploy, no redesign, no contract changes.

## Changed files (this hotfix)

- `core/property_engine/normalizer.py` — central Persian label map; amenity splitting/translation/dedupe.
- `core/filing_review.py` — DTO-level Persianization in `clean_display_items` + `_clean_amenities`.
- `apps/web/templates/ai_chat.html` — track gallery, SVG chevrons, dots container, fullscreen dialog, exact CTA labels, cache `20261211-hotfix-v12`.
- `apps/web/static/js/ai-chat.js` — track gallery engine, shared drag binder, dots, fullscreen viewer, CTA busy/success states, defensive amenity Persianization for stored cards.
- `apps/web/static/css/ai-chat.css` — hotfix block: track, circular SVG arrows, dots, thumbnail strip, fullscreen, legacy-button CTA reset.
- `scripts/test_property_details_dto.py` — 3 new Persianization tests.
- `scripts/test_ai_chat_scripted_ui.py` — counter assertions replaced with dots/fullscreen/CTA assertions.

## Req 1 — Persian specs/amenities: PASS

- Single backend map `_FA_LABELS` in `normalizer.py` (`elevator→آسانسور`, `parking→پارکینگ`, `warehouse→انباری`, `lobby→لابی`, `security→سیستم امنیتی`, `balcony→بالکن`, `terrace→تراس`, + ~40 more known tokens).
- Applied in `_amenities_from_options` (options list/dict/string + boolean inputs), `dynamic_display` labels, details labels, and DTO cleaning in `filing_review.py`.
- Combined provider strings split only under the known-token contract (`elevator: parking: warehouse: …` → separate chips, deduped first-wins). Unknown English tokens preserved verbatim and logged once (`unknown amenity token kept verbatim`). Free seller text never rewritten.
- JS mirror (`FA_AMENITY_LABELS`/`expandAmenityText`) covers cards stored before centralization.
- Browser proof: fixture with raw `"elevator: parking: warehouse: security: lobby"` renders chips `[آسانسور, پارکینگ, انباری, سیستم امنیتی, لابی, بالکن, تراس]`; raw `elevator` fact label renders `آسانسور`.

## Req 2 — Like/Visit CTAs: PASS

- Exact labels: `❤️ پسندیدم` / `📅 افزودن به لیست بازدید`; liked `❤️ پسندیده شد`; selected `📅 در لیست بازدید ✓`; busy `در حال ثبت…` with `aria-busy` + disabled (no duplicates); errors surface via existing notice path.
- Real backend wiring verified end-to-end (persistence asserted in DB: `chat_property_likes=1`, `chat_central_visit_selections=1`).
- **Bonus root-cause fix:** legacy rule `.property-lightbox button{position:absolute;width:2.5rem;height:2.5rem;border-radius:50%;font-size:1.6rem}` (css:1437) was crushing both dialog CTAs into stacked invisible 40px circles (specificity beat `.pd-action`). Same leak hit dots (stacked) and thumbnails. Hotfix block resets position/size/radius with stronger selectors. Measured after fix: Like 224.6×49px, Visit 258.3×49px at 1440×900, both `position:static`.
- Mobile: sticky bottom action bar with safe-area padding remains; CTAs visible at 393/375/320 (harness-checked).

## Req 3 — Gallery motion root cause: PASS

Root cause (two compounding defects, not duration):

1. `.photo-stage img{transition:transform .25s ease}` was **always on**. Positioning the incoming layer "without animation" (by removing `.is-sliding`) still animated it from center out to its off-screen start over 250ms, then the real slide animated it back — the visible opposite-motion snap/jump.
2. The two-layer swap raced image decode (incoming layer transformed before the CDN image was ready → blank flash/pop), with timer/`transitionend` fallbacks and rapid-click retargeting re-entering `finishLightboxSlide` against already-mutated index state.

Fix: single-transform **track** gallery (`.pd-track`, `direction:ltr`, `translate3d(calc(-index*100% + dx),0,0)`), all slides mounted up front, transition exists only while a programmatic slide animates (300ms cubic-bezier), drag writes the same transform with no transition, threshold release animates from the release point, bounds resist at 0.3× and clamp (no wrap), rapid clicks retarget from the currently rendered position (no jump). `touch-action:pan-y` on stage/slides (horizontal drag to JS, vertical page/dialog scroll preserved); overriding the legacy `pinch-zoom` on lightbox images.

Harness proof: arrows, rapid double-dispatch clamp, dot click, keyboard both directions, small-drag snap-back, big-drag commit, thumbnail jump — all PASS.

## Req 4 — SVG chevron arrows: PASS

Glyphs `→/←` replaced with inline SVG `chevron-right` (right button = previous) and `chevron-left` (left button = next), circular 46px (44px touch target ≤760px), translucent blurred background, hover scale 1.07 / press 0.94, disabled-at-bounds opacity. RTL mapping unchanged and verified via harness (right=prev, left=next, `ArrowRight`=prev, `ArrowLeft`=next, swipe left=next).

## Req 5 — Mobile thumbnail strip: PASS

Independent horizontal scroller: `overflow-x:auto`, `flex-wrap:nowrap`, `flex:0 0 auto` thumbs, hidden scrollbars (`scrollbar-width:none` + `::-webkit-scrollbar{display:none}`) without removing scroll, `touch-action:pan-x pan-y` (no gesture conflict with main stage drag), active thumb synced and scrolled into view, no page-level horizontal overflow at 393/375/320 (harness asserts computed style + `scrollWidth/clientWidth`).

## Req 6 — Dots replace counter: PASS

`#property-lightbox-count` (`۱ از ۳ عکس`) removed everywhere (template + JS + CSS no longer drives it). One dot per image at fixed bottom-center of the stage (no layout shift), active dot elongates 7→22px (220ms transition), dots clickable (boundaries disabled via arrows; dots themselves always targetable), windowed to 9 dots when >12 photos (rebuilds only when active dot leaves the window). Fullscreen has its own mirrored dots.

## Req 7 — True fullscreen viewer: PASS

Clicking the main image opens a separate top-layer `<dialog id="pd-fullscreen">` (not `transform:scale`): original image, `object-fit:contain` on near-black background (no crop), prev/next SVG arrows, mirrored dots, drag/swipe (same shared track binder + index), close via × (safe-area aware) or Escape (dialog `cancel` trapped so only fullscreen closes; underlying details dialog and conversation state preserved), returning lands on the same image index in the details dialog. Focus moves to close button on open; scroll locked by top-layer modality.

## Req 8 — Responsive: PASS (Chromium simulation)

1440×900, 393×852, 375×812, 320×640: dialog renders correctly, info scrolls naturally, CTAs reachable (sticky + safe-area), no horizontal page overflow, fullscreen correct at each size. Screenshots: `D:\AnimationStudio\Temp\kilo\hotfix-shots\` (`01-desktop-1440-dialog.png`, `02-desktop-fullscreen.png`, `03-mobile-{393,375,320}-dialog.png`, `04-mobile-{393,375,320}-fullscreen.png`).

## Tests

| Suite | Result |
|---|---|
| Chromium hotfix harness (`shots_hotfix.py`, temp DB + fixture cards shaped like real DTO) | **40/40 PASS**, console errors 0 |
| Unit regression (engine, consumers, DTO incl. 3 new FA tests, conversation state, recommendation, ai-chat flow, share API, card assets, citywide) | **116 tests OK** (25.4s) |
| `scripts.test_ai_chat_scripted_ui` (pyramid + dialog + dots + fullscreen + CTAs) | **OK** (53s) |
| `node --check apps/web/static/js/ai-chat.js` | EXIT 0 |
| `py_compile` changed Python | EXIT 0 |

Counts: PASS 157 checks (40 harness + 116 unit + 1 scripted) · FAIL 0 · NOT RUN: live upstream properties (`61934/43016/19771/62191` real CDN images — sandbox network blocked, owner-run required), >12-photo dots window on live data (logic unit-covered by construction; needs a ≥13-image property), physical-device touch (Chromium touch simulation passed).

## Verdict

**READY WITH CONDITIONS** — conditions: owner local retest at `http://127.0.0.1:8000/ai-chat` (restart local server to pick up changes) with real properties `61934` (apartment), `43016` (house), `19771` (shop), `62191` (land) to confirm live Persianized specs/amenities and image quality; confirm >12-photo dots on any large gallery. No deploy performed.
