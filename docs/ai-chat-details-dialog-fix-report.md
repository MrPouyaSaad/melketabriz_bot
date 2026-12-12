# Advisor24 — Details Dialog Fix (DTO completeness + RTL PageView + Premium layout)

Date: 2026-12-11. Local only. **No deploy.** Reference values from
`advisor24_property_details_reference_v2.html` were treated as layout/interaction
examples only — nothing from it is hardcoded.

## Root causes of missing specs (traced Provider → Normalizer → DTO → Browser)

1. **Browser gate dropped the DTO (decisive):** `CARD_PUBLIC_FIELDS` in
   `apps/web/ai_chat_routes.py:63` allowlisted only legacy scalar fields, so
   `public_cards()` stripped `details`, `thumbnails`, `category_id`,
   `building_type`, `amenity_items`, `descriptions` before sending cards to the
   browser. The dialog therefore fell back to a few scalar chips.
2. **Engine source-kind gate:** `lookup_filing_property` accepted only
   `source_kind == "info"`; an exact-code engine *list* hit fell through to the
   legacy path whose scalar-only filter dropped `details`/`options`/
   `customerDescriptionList` entirely.
3. **Card-asset timeout:** `_build_card_assets` capped the lookup at 8s, below
   the engine's bounded retry window, silently degrading slow-but-healthy Info
   responses to candidate-only fields. Raised to 12s.
4. **Unstructured amenities/descriptions:** provider `options` and
   `customerDescriptionList` were never carried as structured DTO fields.

## Fixes by layer

- `core/filing_review.py`: single `_specs_from_normalized` builder for
  info/list/legacy rows; `clean_display_items` (drop null/empty/duplicate/
  sensitive, bool→دارد, list/dict values stringified, units preserved);
  passes `details` (details[] + inputs-only merged), `amenity_items`
  (from `options`), `descriptions` (full ordered seller paragraphs, redacted),
  `building_type`/`category_id`/`trade_type_code`. Engine list-source accepted.
- `apps/web/central_conversation.py`: `_build_ui_card` forwards cleaned
  `details` (≤60), `amenity_items`, `descriptions`; lookup budget 8s→12s.
- `apps/web/ai_chat_routes.py`: `CARD_PUBLIC_FIELDS` extended with the display
  DTO; `public_cards()` re-sanitizes details/amenities/descriptions at the gate.
  Internal fields (`code`, trade type) remain in API/logic, never displayed.

## Dialog redesign (in-place, no parallel modal)

- Topbar: natural title (leading فروش/اجاره stripped for display only),
  location line, price + price-per-meter; close ×. No ad code, no trade type.
- Desktop RTL: gallery right (16/10 stage, thumbnails, foot hint), info left
  with own scroll: «در یک نگاه» highlights (≤3 real fields), «توضیحات ملک»
  (full paragraphs panel; honest empty note, no invented text),
  «مشخصات کامل» two-column label/value fact grid (all DTO fields +
  scalar fallbacks for legacy cards + price-per-meter), «امکانات و ویژگی‌ها»
  chips from `options`/advantages. Sticky CTA footer: «♡ پسندیدم» /
  «درخواست بازدید» (real Like/Visit endpoints, unchanged semantics).
- Mobile: gallery top, details below, CTAs sticky to bottom, no horizontal
  overflow (verified). Premium dark gradients via tokens (`.pd-*`).

## Gallery RTL contract (fixed)

- Right arrow `→` = previous (index−1), left arrow `←` = next (index+1);
  `ArrowRight` = prev, `ArrowLeft` = next; drag/swipe left = next, right = prev.
- Slide direction corrected: both layers travel the *same* direction
  (next: incoming from right, current exits left — previously layers crossed).
  300ms PageView, fixed stage, counter/thumbnail/main always in sync.
- Bounds clamped (no wrap): prev disabled at first, next disabled at last;
  drag at a bound resists and snaps back; small drags snap back; rapid clicks
  commit the in-flight slide (token-guarded, no races); dialog close cancels
  timers/layers. Thumbnails use `images[].thumbnail`, main stage `images[].image`.

## Tests

| Suite | Result |
|---|---|
| `scripts.test_property_details_dto` (8, new: 4-category completeness, filtering, list-source, public gate) | PASS |
| Engine + consumers + state + recommendation + AI Chat flow/share/assets/citywide | PASS (113 total with DTO suite) |
| MCP published + org + central + lookup + filing catalog (35) | PASS |
| `scripts.test_ai_chat_scripted_ui` (Chromium) | PASS (after updating expectations to clamped bounds + new dialog IDs; also fixed a real bug: author `display:flex` overrode UA `dialog:not([open]){display:none}`) |
| Playwright dialog harness (temp DB) | PASS — apartment: 11 facts, 3 highlights, amenities, 2 description paragraphs, no code/trade leak, title trade-stripped; land/shop/house facts 6/5/7 complete; counter sequence for buttons/keys/drag/thumbs all correct; bounds disabled; small-drag snap-back; zero console errors; mobile no H-overflow |
| Live provider payload comparison (61934 etc.) | NOT RUN from sandbox (upstream unreachable here; owner direct run previously returned 200 for all four codes). Fixture/DTO tests use provider-shaped payloads. |

Screenshots: `D:\AnimationStudio\Temp\kilo\details-shots\` (desktop apartment
dialog + per-category dialogs + mobile dialog). This model cannot view images;
DOM/counter assertions above were verified programmatically.

## Local acceptance

Server restarted with the new code at http://127.0.0.1:8000/ai-chat
(verified: page 200 with `details-v9` assets, session `input_mode=action_only`).
Run command:

```powershell
$env:ADVISOR24_CENTRAL_CHAT_ENABLED="1"; $env:AI_CHAT_SCRIPTED_FLOW_ENABLED="1"
& ".venv\Scripts\python.exe" -m uvicorn apps.web.ai_chat_app:app --host 127.0.0.1 --port 8000
```

Owner check: open any card → full specs per category, no ad code/trade type,
arrows/drag/keys move 1→2→3 and back consistently, Like/Visit work independently.

## Changed files

`core/filing_review.py`, `apps/web/central_conversation.py`,
`apps/web/ai_chat_routes.py`, `apps/web/static/js/ai-chat.js`,
`apps/web/static/css/ai-chat.css`, `apps/web/templates/ai_chat.html`,
`scripts/test_property_details_dto.py`, `scripts/test_ai_chat_scripted_ui.py`,
this report.

## Remaining issues

- Live four-category payload comparison still needs one owner-machine run
  (sandbox cannot reach the provider); code paths are fixture- and
  regression-verified. If a provider field uses a new shape, it will now
  surface through `details` generically rather than being dropped.
- Zoom-on-click retained from before; disabled while sliding/dragging.

## Release readiness

**READY FOR OWNER ACCEPTANCE TEST** (local). No deploy performed.
