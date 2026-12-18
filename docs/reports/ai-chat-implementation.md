# Advisor24 AI Chat — implementation and verification

Implemented locally on 2026-12-01. No production deployment, production environment changes, platform database migrations, or bot changes were performed.

## Repository audit and integration

The existing web application uses FastAPI, server-rendered Jinja templates, static CSS/JavaScript, and a locally hosted Vazirmatn font. There is no frontend package build required for this feature. The platform uses SQLAlchemy and its own authenticated sessions; the public chat intentionally does not import those models, authentication helpers, bot handlers, property data, or startup initialization.

The existing [AI provider](../../core/ai_provider.py) supplies `CHAT_URL`, `MODEL`, `API_KEY_ENV`, and `AIError`. Its synchronous completion implementation and existing content-creator callers are unchanged. The new async adapter reuses that contract and adds an HTTPX transport because cancellable provider streaming cannot safely reuse the synchronous whole-response request function.

The shared router is registered in the [platform application](../../apps/web/main.py). The [standalone app](../../apps/web/ai_chat_app.py) serves the same router and assets without starting the platform, database initialization, or bots. This is the recommended local verification entry point. Existing platform host/HTTPS middleware continues to apply when the router runs inside the platform.

## Files

Created:

- [Standalone app](../../apps/web/ai_chat_app.py)
- [Public routes](../../apps/web/ai_chat_routes.py)
- [Chat page](../../apps/web/templates/ai_chat.html)
- [Chat styles](../../apps/web/static/css/ai-chat.css)
- [Chat client and safe Markdown renderer](../../apps/web/static/js/ai-chat.js)
- [Async provider adapter and Persian system prompt](../../core/ai_chat_provider.py)
- [Independent session store](../../core/ai_chat_store.py)
- [Backend/protocol tests](../../scripts/test_ai_chat.py)
- [Browser tests](../../scripts/test_ai_chat_ui.py)
- [Opt-in live integration probe](../../scripts/probe_ai_chat_live.py)
- This report.

Modified:

- [Platform application](../../apps/web/main.py): import/register the public router only.
- [Requirements](../../requirements.txt): declare `httpx>=0.27.0,<1.0`.

There were pre-existing modified and untracked files in the working tree. They were not part of this implementation. In particular, the reused [AI provider](../../core/ai_provider.py) was already untracked when work began; include that existing dependency when packaging the application.

## Routes and data flow

| Route | Purpose |
| --- | --- |
| `GET /ai-chat` | Public Persian RTL page, no login |
| `GET /ai-chat/session` | Restore or issue an anonymous session |
| `POST /ai-chat/messages` | Validate message/retry, persist turn, stream provider events |
| `DELETE /ai-chat/session` | Delete current conversation and expire cookie |

Browser `fetch()` consumes SSE from the POST response. Events are `start`, `mode`, `delta`, `error`, and `done`. Real provider `choices[].delta.content` is forwarded incrementally; completed text is never split to simulate streaming. Non-SSE JSON responses, if a gateway returns them, are explicitly labeled as a complete-response fallback in the UI.

Only the current assistant message is reconciled during animation frames. Existing conversation nodes retain their identity. The composer is a separate grid row, not an overlay. The UI supports suggested prompts, multiline input, IME-safe Enter handling, Shift+Enter, reduced motion, copy, retry, stop, errors, a reset confirmation, safe areas, viewport resizing, and scrolling that follows only while near the bottom.

Stopping aborts browser fetch. ASGI disconnect cancellation closes the HTTPX response and saves the partial answer in a cancellation-shielded cleanup. No artificial token delay is introduced. Browser tests assert that the upstream fixture actually receives cancellation, rather than merely hiding its output.

## Live Chabokan evidence

The configured `FREE_AI_API_KEY` was present and used server-side. Its value was not printed or returned to the browser. Model: `chabok/free`; endpoint inherited from the existing provider: `https://ai.chabokan.net/v1/chat/completions`.

The initial sandboxed attempt failed with a network error. Repeating the local server outside the network restriction succeeded:

| Live request | Transport | Delta events | First token | Total duration | Persisted response |
| --- | --- | ---: | ---: | ---: | ---: |
| Persian buying-budget question | Genuine SSE | 62 | 5.220 s | 5.621 s | 490 characters |
| Follow-up asking the same budget | Genuine SSE | 21 | 4.047 s | 4.116 s | 45 characters |

Both requests completed without provider errors. The second request recalled the budget; four messages were persisted in the same session. These are observed timings for two requests, not latency guarantees.

A separate real browser interaction submitted a Persian purchase question, displayed partial text while the Stop control remained visible, then rendered a completed answer with a list. Refresh restored both messages. The preferred public URL `https://advisor24.ir/ai-chat` has not been deployed or tested.

## Sessions and persistence

- A cryptographically random 256-bit bearer identifier is issued in a host-only, HttpOnly, SameSite=Strict cookie scoped to `/ai-chat`. HTTPS uses `Secure`.
- The browser does not store messages or tokens in localStorage and does not send a session ID in JSON or URLs.
- Only the identifier's SHA-256 digest is stored in the database. A different cookie cannot read or retry another conversation.
- Fixed 24-hour expiration from creation; refresh does not extend it. Expired records are inaccessible immediately and are physically purged when a new session is created.
- Default database: `runtime_data/ai_chat.sqlite3`, outside served static files. Optional `AI_CHAT_DB_PATH` selects a dedicated local path; no environment file was changed.
- Last 40 messages retained; model history is additionally capped at 24,000 characters, beginning at a user message. Older messages beyond this retention window are removed.
- Partial responses checkpoint approximately every 250 ms and at completion/cancellation. A hard process crash may lose the latest checkpoint interval; an unfinished lease expires after at most 100 seconds.
- SQLite transactions coordinate session generation leases and rate limits across processes sharing the same local database. This is a single-host MVP, not distributed storage. Separate hosts must not each use independent quota databases for a shared public deployment.
- Only one response may be generated per session. Retry replaces the selected assistant answer and discards later turns. Starting a new conversation is disabled until active generation is stopped or completed.

## Security and limits

| Control | Implemented value |
| --- | --- |
| Message | 1–4,000 characters |
| HTTP request body | 20,000 bytes, checked incrementally |
| Body receive timeout | 10 seconds |
| Provider connection/read timeouts | 10 / 35 seconds |
| Total generation timeout | 90 seconds |
| Requested provider output | 2,048 tokens |
| Forwarded output bound | 16,000 characters |
| Per-IP sends | 6/minute and 80/day |
| Per-session sends | 40/day |
| Global sends | 1,000/day |
| Session creation/reset | 20/hour per IP |
| Session reads | 180/minute per IP |
| Stored session cap | 10,000 |

Quotas count accepted attempts, including provider failures, to bound abuse and cost. They persist across cookie resets and process restarts. Client IP comes from ASGI, never directly from arbitrary forwarding headers; proxy trust must remain narrowly configured when deployed.

API requests require a custom same-origin header; cross-origin Origin/Sec-Fetch-Site values are rejected and no permissive CORS is added. HTTP error details do not reflect supplied input. Responses use no-store. The page uses a restrictive self-only CSP, frame denial, and no-referrer.

Markdown supports headings, bold, italic, lists, links, code blocks, inline code, and simple tables. It creates DOM nodes/text nodes instead of interpreting raw HTML. Only absolute HTTP(S) links are allowed, with noopener/noreferrer. Script tags, event handlers, and javascript links remain inert text. The renderer is intentionally a small Markdown subset, not a full CommonMark engine.

Logs contain status, fixed error codes, duration, and character counts, not messages, cookies, or provider credentials. No property database or live listings are connected. The Persian system prompt instructs the model to ask clarifying questions, distinguish estimates from verified facts, and avoid invented prices/listings. Model output still requires human judgment.

## Verification results

| Suite | Passed | Skipped | Failed |
| --- | ---: | ---: | ---: |
| Backend/session/security/provider protocol | 23 | 0 | 0 |
| Chromium UI (12-test run + 3 additional focused tests) | 15 | 0 | 0 |
| Existing content-creator regression suite | 26 | 1 | 0 |
| **Total automated tests** | **64** | **1** | **0** |

The existing suite's skipped case is its opt-in live provider test. It is not counted as passed. Live integration was separately exercised as described above.

UI coverage includes widths 320, 375, 390, 768 and 1280; RTL; immediate user messages; typing; incremental rendering; stop before/after the first token; upstream cancellation; partial persistence; refresh; follow-up; reset; retry without duplicate turns; copy; Markdown/XSS safety; error handling; cross-browser isolation; manual scrolling; and viewport height reduction simulating keyboard resizing.

The first browser run found two timing assumptions in tests: viewport resize was checked before its resize event, and the scroll test moved upward before enough content existed to leave the near-bottom threshold. Tests now wait for those conditions. Visual review also led to fixing welcome-screen scrolling during resize. Final relevant runs pass.

JavaScript syntax validation passed; editor diagnostics reported no errors in the new source/test files. Production reverse-proxy buffering, real iOS/Android virtual keyboards, Safari, and the entire unrelated repository test collection were not tested. The broader platform app was not started, to avoid unrelated startup/database effects.

## Run locally

From the repository root in PowerShell, using the existing configured environment:

```powershell
.\.venv\Scripts\python.exe -m uvicorn apps.web.ai_chat_app:app --host 127.0.0.1 --port 8092 --no-access-log
```

Open <http://127.0.0.1:8092/ai-chat>. The standalone app reads the existing root `.env` using python-dotenv without overriding process environment. It requires `FREE_AI_API_KEY`; the browser never receives it. HTTPX is declared in the normal project requirements and was already available in this environment.

Tests:

```powershell
.\.venv\Scripts\python.exe -m unittest scripts.test_ai_chat -v
.\.venv\Scripts\python.exe scripts/test_ai_chat_ui.py -v
.\.venv\Scripts\python.exe scripts/smoke_content_creator.py
.\.venv\Scripts\python.exe scripts/probe_ai_chat_live.py http://127.0.0.1:8092
```

Browser tests need Playwright and Chromium in the test environment (both were available). They start a temporary local server on port 8093, use a temporary database, and mock only the provider. The live probe uses the actual provider and consumes real request quota.

## Remaining deployment checks

There are no known failing implemented-feature tests. Before public rollout, verify the canonical host and trusted proxy settings, persistent private storage permissions, and that the reverse proxy honors `X-Accel-Buffering: no` with a timeout beyond 90 seconds. These production settings were not changed. Validate mobile keyboards on physical devices and the chosen public domain before making a production acceptance claim.
