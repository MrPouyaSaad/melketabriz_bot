# MT-CUSTOMER-RELATIONS-03 — independent visit worker

The worker polls only the existing central visit outbox. It does not process
advisor lead reports. A SQLite immediate transaction claims one event for
600 seconds; only the exact lease can acknowledge it. Delivery is bounded to
30 seconds. A graceful stop finishes current work before claiming again.
Failed events back off for 30, 60, 120 and 240 seconds, up to five attempts.
The stored error is a fixed classification, not a remote response or secret.

The destination is the organization's bound Owner's verified, subscribed
Reporter management chat. The CEO role can read the same inbox. This is not a
direct delivery to a Dot. Only the property code, case/request identifiers,
time, structured need summary and status appear in the report.

On restart expired leases are reclaimed. A delivery already marked delivered
in Reporter is acknowledged without a second send. Visit idempotency keys are
global to the event and recognize previous tenant-scoped keys. An unknown
result (Reporter still says sending after a transport interruption) is never
resent automatically: reconcile the external result and the durable Reporter
ledger first. Exhausted rows are retained for inspection.

## Sandbox operation

Back up an isolated central SQLite database and explicitly apply migration
006 via the existing AI Chat migrator with the --central flag. No existing
events or delivery attempts are reset.

Run the focused suite without delivery credentials:

    .\.venv\Scripts\python.exe -m unittest scripts.test_central_customer scripts.test_ai_chat_reporting

When sandbox delivery is separately authorized, use the verified sandbox
Reporter source via ADVISOR24_CENTRAL_REPORTER_SOURCE_BOT_ID and set
ADVISOR24_CENTRAL_REPORTER_ENABLED=1 in that isolated runtime. Launch:

    python -m core.central_visit_worker <sandbox.sqlite3>

The [systemd example](../../deploy/org-sandbox/central-visit-worker.service.example)
is not installed. Stop the worker and remove the enable flag to roll back;
retain the outbox and Reporter ledgers. Do not clear uncertain states to
force replay.

## Phone verification

No deployed provider is named in repository settings or documentation. Use
the existing HTTPS adapter contract: server authentication, one-time proof
consumption bound to the exact central conversation, expected issuer,
normalized verified mobile number, and verification within five minutes.
Rejected, replayed or unverified proofs must not count as verification.
See [MT-CUSTOMER-RELATIONS-02](mt-customer-relations-02.md).
No external provider or live transport was activated.
