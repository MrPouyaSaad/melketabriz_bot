# MT-MARKETING-AGENT-01 — draft-only marketing workflow

Stay on the organization development branch. The existing explicit
organization migration adds one idempotent analysis snapshot per campaign
mission through org_marketing_analyses; no listing, chat or production
schema is changed by running the test suite.

## Daily operating sequence

1. CEO creates a MARKETING_MANAGER mission with a stable date-based request key.
2. Marketing uses the installed Metricool connection's **read-only** analytics
   tools for Instagram and the explicitly authorized brand. Query each
   connector separately (posts, reels, stories), with the same date range
   and comparable organic/paid coverage. Normalize the returned per-content
   rows into analyze_campaign_metrics: metricool, source_reference, start,
   end, items. Supply stable IDs and observed topic/campaign labels; do not
   invent labels or use personal audience data. This API accepts normalized
   input; it does not authenticate an export or call Metricool itself.
3. Pick a supported signal from that analysis. Call request_filing_files with
   its ID and the proposed area, purchase budget and stable request key.
   The decision to test a topic is backed by historical engagement; the
   area/budget brief is an editorial hypothesis, not measured buyer demand.
4. Filing calls find_requested_files and approve_marketing_files using
   documented evidence for every filing criterion. The backend checks current
   publication, sale type, area and price against the linked request. Free-form
   reports and unapproved candidate rows cannot authorize content.
5. Marketing calls submit_marketing_plan with the parent ID, child filing ID
   and current parent revision. It rechecks the approved listing snapshot
   against current Advisor24 data, then stores a draft story, carousel, reel,
   video shot list, caption and CTA. The CEO reads it through get_mission_report.
   No publish/schedule tool is invoked and no image is uploaded or transformed.

The current Metricool connector's metadata lists these organic measures:

| Format | Views | Reach | Interactions | Saves | Shares |
| --- | --- | --- | --- | --- | --- |
| Posts/carousels | IGPO28 | IGPO14 | IGPO12 | IGPO15 | IGPO27 |
| Reels | IGRE23 | IGRE11 | IGRE09 | IGRE12 | IGRE21 |
| Stories | Only if returned by the selected connector | IGST10 | Only if returned | Only if returned | Only if returned |

Use null for unavailable fields. Group totals remain null when any observation
is missing; coverage counts explain that difference. Engagement uses only
paired observed reach and interactions, compares within the same format,
and normalizes per 100 reached. Summed per-post reach is not distinct account
reach. Topic signals need at least two complete observations for each of two
different topics; they do not establish causation, market demand or ROI.

## Sandbox and rollback

Run:

    .\.venv\Scripts\python.exe -m unittest scripts.test_org_marketing scripts.test_org_expansion scripts.test_org_mcp_oauth

The test automates the identifier handoff across roles, uses synthetic
Metricool-shaped rows and a fake listing, and verifies missing data, wrong
roles, missing approval and source changes. No real analytics or posting
call is made by the test. Daily scheduling and a production role's access to
the Metricool plugin have not been activated; confirm those separately.
Disable the organization gateways and revert the application code to roll
back; retain the additive analysis table and mission history.
