# Story capability access (backend infrastructure)

Shared between AI Chat (public) and CRM (superadmin). AI Chat runs on the
AI Chat app; superadmin management runs on the CRM superadmin panel.

## Database tables (additive)
- `ai_chat_story_access` — allowlist of phone numbers.
- `ai_chat_story_bale_links` — one-time links connecting a phone to a Bale identity.
- `ai_chat_story_otp` — hashed, single-use 4-digit OTP challenges.
- `ai_chat_story_sessions` — server-side sessions with scope `story`.
- `ai_chat_story_events` — usage records (phone, property_code, action, result).

Migration: `deploy/migrations/20261216_0004_ai_chat_story_access.sql`.

## Authentication flow
1. Client calls `POST /api/ai-chat/story/otp/request` with `{phone}`.
2. Backend normalizes the phone and checks the allowlist.
   - Not allowed/disabled -> HTTP 403.
   - Allowed but Bale not connected -> returns `{status:"needs_bale_connect", connect_url}`.
     User opens `connect_url` in Bale (deep link `?start=story_<token>`); the
     reporter bot confirms and stores `bale_user_id`/`bale_chat_id`.
   - Connected -> sends a 4-digit OTP to the connected Bale account and returns
     `{status:"otp_sent", expires_in:180, resend_in:60}`.
3. Client calls `POST /api/ai-chat/story/otp/verify` with `{phone, code}`.
   - On success returns `{status:"authenticated", scope:"story", session_token, expires_in}`
     and sets the HttpOnly cookie `advisor24_story_session` (path `/ai-chat`,
     SameSite Strict, 24h).
4. `GET /api/ai-chat/story/access` returns the current status:
   - `{status:"authenticated", scope:"story", phone, bale_user_id, expires_at}`
     when the cookie session is valid.
   - With optional `?phone=`, returns `not_allowed` / `disabled` /
     `needs_bale_connect` / `allowed`.
   - Otherwise `{status:"unauthenticated"}`.
5. `POST /api/ai-chat/story/session/logout` revokes the session and clears the cookie.
6. `POST /api/ai-chat/story/events` records a usage event. Requires a valid
   story session cookie. Body: `{property_code, action, result}`.

## Security rules
- OTP TTL: 3 minutes. Max 5 attempts. Single use. Stored hashed (PBKDF2).
- Resend cooldown: 60 seconds.
- Rate limits: 5 requests per phone / 15 min, 10 per IP / 15 min.
- Disabling an allowlist entry revokes all its active story sessions.
- Removing an entry revokes its sessions.
- Story sessions are independent of the public chat session and CRM login.

## Superadmin management (CRM panel)
Permission: `story.access.manage` (superadmin only).
- `GET /api/superadmin/story-access?q=`
- `POST /api/superadmin/story-access` body `{phone}`
- `PUT /api/superadmin/story-access/{phone}` body `{enabled, phone}`
- `DELETE /api/superadmin/story-access/{phone}`
- `POST /api/superadmin/story-access/{phone}/revoke-sessions`

Phone numbers are normalized to `09XXXXXXXXX`; duplicates are rejected.

## Bale connection
Reporter bot handles deep link `?start=story_<token>` and calls
`confirm_bale_link`, which stores the Bale user/chat ids on the allowlist row
and marks `connection_status = connected`.
