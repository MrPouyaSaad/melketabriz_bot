# Advisor24 Property MCP: listing posts and private filing reports

These workflows are independent. Filing reviews listings and reads aggregate
counts; only the authenticated marketing/Dot role prepares posts or delivers.
This change does not deploy either workflow or create or change a schedule.

## Published listings and public channels

- `search_properties`, `get_property` and `get_properties_batch` add nullable UTC
  ISO 8601 `published_at` and `updated_at` on successful listing records. The
  lookup path is source → bot parser → property lookup API → MCP. Search uses
  the same source through the existing engine or its direct fallback.
- The live publisher's source record for 62116 exposes `createdAt`, `updatedAt`
  and the current status object, but no publication event timestamp or history.
  The record shows creation on December 2 and an update on December 12; neither
  identifies publication. Re-publication semantics are unverified. The local
  adapter leaves `published_at` null rather than guessing.
- Filing uses `search_properties(query={"sort":"updated_at_desc"})` and
  follows `next_request` unchanged. The default search path is unchanged.
  The opted-in path requests `sort=-updatedAt` from the existing supplier
  endpoint. Native ordering could not be confirmed from this environment, so
  the adapter verifies a bounded traversal and globally orders all eligible
  rows before slicing the requested MCP page. Invalid timestamps are excluded.
  Page 1 creates a bounded, process-local snapshot (five minutes, up to eight
  runs retained). Later pages use the token in `next_request`, with the same
  query and page size; they never rescan the catalog. An unavailable, expired
  or mismatched token returns `incomplete`, not a fresh list.
  If totals, pages or source identities cannot verify traversal, it returns
  `incomplete`. The consumer checks the same ordered snapshot across pages and
  returns at most ten distinct codes updated in the inclusive 60-minute window
  ending at the start of the run, even if published earlier. `published_at`
  is not involved. `filing_handoff` returns codes only and does not publish.
- `preview_property_channel_post(code)` returns the exact validated Telegram
  preview caption and URLs in the existing publisher payload's order. Price
  and verified specs are in the caption. Unverified contact material blocks
  preparation; media limits are surfaced rather than dropping photos.
- `publish_property_to_telegram(code, dry_run=false)`: same publisher, payload,
  and preview; the MCP transport applies marketing authorization and records
  delivery outcomes. Existing published links are not sent again.
- `publish_property_to_bale(code, dry_run=true)`: no caller-provided destination.
  Live mode requires secure settings `ADVISOR24_BALE_PUBLIC_SEND_ENABLED`,
  `ADVISOR24_BALE_PUBLIC_TOKEN`, and `ADVISOR24_BALE_PUBLIC_CHANNEL_ID`. It
  checks channel type, bot identity and channel posting permission using Bale
  Bot API reads before any send. A single photo uses `sendPhoto`; 2–10 use
  `sendMediaGroup` with the common caption on the first photo. Actual provider
  acceptance of this album/URL format is not verified by offline tests.
- WhatsApp only receives a manual preparation package; no send tool. For 62116,
  the existing browser evidence is one photo plus caption. The shared package
  contains 10 photos. Full-gallery parity in WhatsApp and an official API
  capable of posting into this Channel have not been verified.

## Private filing report

- `get_filing_price_band_counts()` is read-only with respect to the property
  catalog. It scans the same public provider at the server, independently of
  the ranked search pages. Pagination totals, repeated records, conflicting
  duplicate codes and two consistent scans are checked. Invalid/nonpositive
  prices and the 35–40 gap are not counted. A provider error or an unverified
  scan returns `status: incomplete, counts: null`, never a list of zeros.
- Reports are immutable by ID. `preview_private_filing_report(report_id)`
  returns the same Persian text and PNG used by the sender, without reading
  the destination. `send_private_filing_report(report_id)` accepts only the ID.
  It never sends incomplete data and resolves the destination using the
  active central reporter and the existing verified, opted-in owner identity.
  The owner must match the organization binding and the private Bale chat
  must match the verified user and bot. It does not use the AI Chat reporter.
- Private live delivery remains off unless secure settings
  `ADVISOR24_BALE_FILING_SEND_ENABLED` and the verified organization owner
  binding `ADVISOR24_FILING_HOSSEIN_OWNER_ID` are configured. Dot's 08:30
  preparation / 09:00 sending schedule in Asia/Tehran stays unchanged.

## Delivery and recovery

Use the existing organization bearer principal mapped to `MARKETING_MANAGER`
for preview/delivery tools. The MCP ingress must forward that credential to
the existing principal; a lookup key or filing role is not sufficient.
Set `ADVISOR24_PROPERTY_DELIVERY_DB` to a persistent local SQLite path shared
by processes serving the same MCP instance. No credential or raw private
report destination is stored in the delivery ledger. No application setting
was enabled by this change.

States are separate per code and channel, or per report ID and text/photo.
Confirmed sends are skipped. Explicit provider rejections are retryable with
the same payload. An interrupted claim or ambiguous provider response is
not retryable until an operator checks the actual destination (after the
original worker stops) and records the confirmed receipt or confirmed absence
using `Ledger.reconcile`. This operation is not exposed as an MCP tool.
