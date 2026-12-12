# Advisor24 AI Chat — Premium UI Redesign + Unified Engine Integration

Date: 2026-12-11. Local acceptance build. **No production deploy, publish,
migration, or production service change was performed.**

Owner live-smoke of the Unified Engine (prior step) is confirmed:
61934 apartment 200/4 thumbs, 43016 house 200/9, 19771 shop 200/3,
62191 land 200/2 — all HTTP 200 with thumbnails.

## A. UI Implementation

Real AI Chat upgraded in place (no parallel/demo frontend):

- **Property cards (vertical, image-first):** full-width media on top
  (`aspect-ratio: 16/10`, `object-fit: cover`, `object-position: center`),
  thumbnail URL in cards, skeleton with the same fixed ratio while loading,
  broken-image fallback ends in a «تصویر در دسترس نیست» label (no layout break).
  Card layout changed from horizontal row to vertical image-driven card.
- **Category-dynamic specs:** apartment (rooms/floor/year), land (plot width
  «عرض قطعه», direction «موقعیت», build percent, deed), shop (front length,
  shop height, floor area, passage) — driven by engine `details[]` + `category_id`.
  Apartment fields are never imposed on land/shop cards.
- **Design tokens:** central premium tokens in `:root` (`--radius-card`,
  `--radius-panel`, `--motion-gallery`, `--ease-gallery`, `--surface-card`,
  `--surface-stage`) on the existing dark theme + Vazirmatn, no new dependency.
- **Composer:** token-based gradient surface + shadow, clear focus ring,
  dashed locked state (`.is-action-only`) with reduced opacity; auto-resize
  and Enter/Shift+Enter behavior unchanged.
- **Cache:** template assets bumped to `20261211-pageview-v8`.

## B. Real Backend Integration

- Search/details flow through the Unified Property Engine (Info-first,
  thumbnails preserved in cards, originals in gallery, dynamic `details[]`,
  complete seller description, `hidePrice` ⇒ no price rendered).
- Land search is active (registry `land_residential`, provider filter
  «زمین یا ملک کلنگی» + engine hard-filter drops mixed rows).
- Pyramid `6 → 4 → 2 → ≤2`, Like/Visit signals, batch tokens, CRM handoff,
  and conversation history are unchanged (regression suites green).

## C. Conversation State

Implemented on the existing state machine (no parallel machine):

- **Server (`core/ai_chat_flow.py`):** `TEXT_INPUT_STEPS` (budget/specs/timing
  — free text is genuinely parsed there) vs `ACTION_ONLY_STEPS`
  (route/motivation/property-type/region/results/complete);
  `input_mode_for_step()`, `allowed_action_labels()`, `text_allowed_for_action()`.
- **Server (`apps/web/ai_chat_routes.py`):** `GET /ai-chat/session` returns
  `input_mode`; `POST /ai-chat/messages` rejects non-button free text at
  action-only steps with a controlled **409 before persisting any message**
  («برای ادامه، یکی از گزینه‌های نمایش‌داده‌شده را انتخاب کن»). Existing guards
  retained: duplicate `message_id` 409, active-generation 409, scripted retry 409.
- **Client (`apps/web/static/js/ai-chat.js`):** `busy || actionOnlyInput` locks
  textarea + hides send; placeholder switches to
  «برای ادامه، یکی از گزینه‌ها را انتخاب کن…»; composer submit/Enter guard with a
  Persian notice; state re-fetched after each scripted turn
  (`refreshInputMode`) and restored from `session` on load/refresh; errors and
  aborts always release the lock in `finally` (no permanent lockout).
- **Verified in a real Chromium harness:** input disabled at route step ✔,
  enabled at the (free-text) budget step ✔, disabled at the region step once
  settled ✔.

## D. Property Cards

- Thumbnail in cards ✔ (first card eager/high-priority, rest lazy), original
  only in the gallery ✔, photo-count badge, fixed-ratio skeleton, broken-image
  fallback ✔.
- «❤️ پسندیدم / ❤️ پسندیده شد» wired to the real Like endpoint; toggle is
  idempotent, failure re-paints from server state (scripted-UI acceptance
  asserts «پسندیده شد»).
- «می‌خوام بازدید کنم / ✓ در لیست بازدید» independent of Like; real Visit flow,
  duplicate-safe, disabled while submitting.
- Price hidden when `hidePrice` (price is null end-to-end) ✔.

## E. Property Details / Gallery

- **True PageView slide:** two-layer stage; current image exits while the next
  enters from the side, fixed `4/3` stage (no height jump, no page jump),
  300ms `cubic-bezier(.22,.61,.36,1)`, `prefers-reduced-motion` ⇒ instant swap.
- Interactions: prev/next buttons, ArrowLeft/ArrowRight, RTL-consistent
  direction, pointer drag (mouse + touch) with follow-finger offset,
  18%-width commit threshold and snap-back, counter «۱ از ۳ عکس», thumbnail
  strip (now actual thumbnail URLs, active-synced, scrolls into view),
  direct thumbnail selection slides to the target.
- Performance/cleanup: only neighbor images preloaded (prev+next after commit),
  all gallery images are never downloaded at once, animation token prevents
  stale-transition races, rapid shifts commit the in-flight slide instantly,
  dialog close cancels timers/transforms and clears the incoming layer;
  listeners are persistent (no per-open leaks). Zoom-on-click is suppressed
  right after a drag.
- Dialog content from the engine DTO (never raw provider JSON): dynamic
  detail chips (up to 12 provider attributes labelled «نام: مقدار واحد»),
  advantages, full description, price + price-per-meter, visit/like actions.

## F. Tests (PASS / FAIL / NOT RUN)

| Suite | Result |
|---|---|
| `scripts.test_conversation_state` (new, 11 tests) | PASS 11/11 |
| Unified engine + consumers + recommendation + AI Chat flow + Share + card assets + citywide (94) | PASS |
| MCP published + org MCP + central customer + lookup API + filing catalog (35) | PASS |
| `scripts.test_ai_chat_scripted_ui` (Chromium acceptance) | PASS (1 transient browser flake on first run; passed on re-runs) |
| Playwright screenshot harness (temp DB) | PASS — cards rendered, land chips dynamic, gallery counters ۲ از ۲ → ۱ از ۲ after ArrowLeft, input locks verified, zero app console errors (one harness-only fake-CDN 404) |
| `node --check ai-chat.js`, `py_compile` changed modules | PASS |
| Live write tests (real Like/Visit against production data) | NOT RUN — only with owner test data, per instructions |

Screenshots: `D:\AnimationStudio\Temp\kilo\pageview-shots\` (desktop cards,
gallery mid-slide, gallery after slide, mobile cards, mobile gallery).

## G. Local Runtime

Server is running in this session at **http://127.0.0.1:8000/ai-chat**
(health: page 200; `GET /ai-chat/session` → `flow_enabled=true`,
`input_mode=action_only` at the route step).

Exact run command (from repo root):

```powershell
$env:ADVISOR24_CENTRAL_CHAT_ENABLED="1"; $env:AI_CHAT_SCRIPTED_FLOW_ENABLED="1"
& ".venv\Scripts\python.exe" -m uvicorn apps.web.ai_chat_app:app --host 127.0.0.1 --port 8000
```

Owner scenarios per mission §12 (search, details, like, visit, loading-lock,
mandatory choice, mobile) can be exercised against this local server; Like/Visit
writes go to the local dev store only.

## H. Changed Files (this mission)

- `core/ai_chat_flow.py` — input-mode step classification + action-label validation.
- `apps/web/ai_chat_routes.py` — session `input_mode`, pre-persist 409 guard.
- `apps/web/static/js/ai-chat.js` — state lock, loading notices, dynamic card
  specs, gallery PageView slide/drag/thumbnail strip/preload/cleanup.
- `apps/web/static/css/ai-chat.css` — premium tokens, vertical cards, skeleton,
  gallery layers, composer locked state.
- `apps/web/templates/ai_chat.html` — second gallery layer `<img>`, cache v8.
- `scripts/test_conversation_state.py` — new state tests (11).
- `docs/ai-chat-premium-pageview-report.md` — this report.

## I. Remaining Issues

1. Live end-to-end owner acceptance (real search → like → visit writes) still
   pending owner manual test on the local server; automated write tests were
   intentionally not run against real data.
2. The scripted-UI browser test flaked once on first run (passed on re-runs) —
   timing-sensitive; worth watching but not a product defect found.
3. Cards show the first 8 images (existing cap); gallery uses the same DTO list.
4. Image `zoomed` mode still uses the pre-existing scale toggle; it is disabled
   while sliding/dragging.

## J. Release Readiness

**READY FOR OWNER ACCEPTANCE TEST**

## K. Deployment Preparation (plan only — NOT executed)

1. **Pre-deploy checks:** owner acceptance sign-off on local; re-run the suites
   in §F; confirm `ADVISOR24_UNIFIED_PROPERTY_ENGINE` flag state and
   `AI_CHAT_SCRIPTED_FLOW_ENABLED=1` in the target environment; verify contact
   encryption keys are configured (contact dialog depends on them).
2. **Deploy order:** backend + frontend together (session payload and client
   are coupled via `input_mode` and the gallery layer markup); bump/verify the
   `pageview-v8` asset version after deploy. No DB migration is required.
3. **Smoke after deploy:** load `/ai-chat`, confirm zero console errors;
   walk route→type→budget→region locked/free states; open a land and an
   apartment card; slide the gallery (buttons, keys, drag); like + visit with
   a test account; check `app_logs` for `source.share` 400 recurrence.
4. **Rollback:** set `AI_CHAT_SCRIPTED_FLOW_ENABLED=0` to bypass scripted
   locking (LLM chat path), and/or `ADVISOR24_UNIFIED_PROPERTY_ENGINE=0` for
   engine routing; frontend/backend pair reverts together (no schema change,
   no data migration to undo).
