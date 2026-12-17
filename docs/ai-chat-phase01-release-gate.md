# AI Chat Phase 01 — Release Gate and Rollback Plan

## 1. Database persistence in release

- `AI_CHAT_DB_PATH` env var selects the database. Default: `<repo>/runtime_data/ai_chat.sqlite3`.
- Release controller (deploy/release.py) treats `AI_CHAT_DB_PATH` as `sqlite_backup_env`.
- Requirement: `AI_CHAT_DB_PATH` must point to a **shared, persistent** path outside any per-release directory and outside the served static tree. It must not change when `current` symlink switches.
- All services (web AI Chat routes, central customer routes, reporter worker, visit worker, CRM manager, dashboard) must read the same path.
- Encryption/index keys (`AI_CHAT_CONTACT_ENCRYPTION_KEY`, index keys) must stay constant across releases; changing them breaks decryption of existing contact rows.
- No release may start a service that silently creates an empty database. Gate checks file existence first.

## 2. Pre-deployment gate (all must pass; stop on any failure)

1. Database file exists at `AI_CHAT_DB_PATH`.
2. No uncheckpointed WAL surprise: if `-wal`/`-shm` exist, checkpoint or quiesce first; back up with SQLite `.backup` (WAL-aware).
3. Backup integrity: `PRAGMA integrity_check` = ok on backup.
4. Current DB integrity: `PRAGMA integrity_check` = ok.
5. Foreign keys: `PRAGMA foreign_key_check` empty.
6. Schema version >= 16 (migrations 014, 015, 016 applied).
7. All valid messages migrated: `chat_messages` count + `chat_message_recovery` count == auditable total (23 in this phase's baseline).
8. Orphan session messages present in recovery table (dedup by source_session_id + message_id).
9. Migration idempotent: re-run produces no duplicate rows.
10. All related services connect to the same DB path and schema version.
11. Reporter and visit worker use the same `AI_CHAT_DB_PATH`.

Run: `python scripts/check_ai_chat_release_gate.py "$AI_CHAT_DB_PATH"`

## 3. Migration rules

- Additive only. No reset, no drop, no empty replacement database.
- Run `python -m core.ai_chat_schema "$AI_CHAT_DB_PATH" --central`.
- Migration 015 copies session messages into `chat_messages` for attached conversations (idempotent).
- Migration 016 copies orphan session messages into `chat_message_recovery` (idempotent, no owner assigned).
- Expired sessions are migrated/recovered before cleanup in `ChatStore.create()`.

## 4. Rollback plan

Rolling back code to the previous version is NOT automatically safe because:
- Old code reads `sessions.messages` and may overwrite/delete `chat_messages` (old writers did not know about the new table).
- New messages created after migration exist only in `chat_messages`.

Safe rollback procedure:
1. Do NOT restore an old database backup over the new one (would delete new customer messages).
2. Keep `chat_messages` and `chat_message_recovery` tables in place (additive; old code ignores them).
3. If old code path runs, it must treat `sessions.messages` as cache only and must not delete rows from `chat_messages`.
4. If a true rollback to pre-migration DB is unavoidable, first export post-migration messages via `scripts/recover_ai_chat_messages.py --backup <new> --db <old> --apply` (dry-run first), then accept loss of messages created after migration only if recovery covers them.
5. Preferred: forward-fix instead of rollback.

## 5. Readers/writers matrix

| Component | Reads | Writes |
|---|---|---|
| core/ai_chat_store.py (create/read/begin/save/delete, central flow) | sessions, chat_messages, chat_conversations | sessions, chat_messages, chat_message_recovery |
| core/ai_chat_manager.py | chat_messages (fallback sessions) | none |
| core/ai_chat_dashboard.py | chat_messages (fallback sessions) | none |
| core/central_customer.py (messages) | chat_messages (fallback sessions) | none |
| apps/web/ai_chat_routes.py (message stream) | store.read/begin | store.begin/save (persists chat_messages) |
| apps/web/central_customer_routes.py | CentralCRM.messages (chat_messages) | none |
| Reporter / visit worker | platform DB + AI_CHAT_DB_PATH | read-only AI chat |

All persistent history readers use `chat_messages` as source of truth, with `sessions.messages` as temporary cache/context only. No legacy path may overwrite or delete `chat_messages`.
