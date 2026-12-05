# MT-AGENT-02 — local organization MCP

The existing Advisor24 Property connection has listing and Telegram tools, not
organization tools. Do not reuse that connection or its credentials for agents.
This bridge reuses the organization REST API and has no listing write,
publication, customer messaging or advisor chat tools.

| MCP role | Tools |
| --- | --- |
| CEO | create_filing_mission, list_missions, get_mission, review_filing_report |
| FILING_MANAGER | list_missions, get_mission, lookup_mission_properties, update_mission_status, submit_filing_report |

Read the mission to get the current revision before a write. Review chooses
`changes_requested` or `accepted`; after a correction request, Filing starts
the same mission again. The CEO reads each report directly from mission history.
Duplicate submissions using the same revision are rejected by Advisor24.
There is no webhook, background agent scheduler or push notification.

## Local validation

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-org-mcp.txt
.\.venv\Scripts\python.exe -m unittest scripts.test_org_mcp scripts.test_org_core scripts.test_ai_chat_crm scripts.test_ai_chat_reporting
```

The protocol test uses two MCP client sessions, isolated SQLite, synthetic role
tokens and three fake code responses. The test passes the mission ID and revisions
between clients; no human transfers report text. It is not a hosted Dot test.

For a local MCP-capable client, use the Python interpreter as the stdio command,
with arguments `-m scripts.org_mcp --role CEO` or
`-m scripts.org_mcp --role FILING_MANAGER` and the repository root as its
working directory. The local Advisor24 test server must already be running on
loopback with its organization schema and a **synthetic** owner binding.
Set `ADVISOR24_ORG_MCP_ORIGIN` to its HTTP loopback origin if needed.

Inject only the matching `ADVISOR24_ORG_TOKEN_CEO` or
`ADVISOR24_ORG_TOKEN_FILING_MANAGER` into each bridge process from the client
host's secret configuration. Do not place secrets in commands, prompts, source
control or plugin archives. The bridge checks the authenticated role via
`GET /api/internal/org/v1/identity`; the API independently enforces all access.
The bridge refuses non-loopback URLs, does not follow redirects and does not use
environment proxy settings.

## Hosted Dot boundary

A local stdio server is not automatically available to a hosted Dot. A hosted
installation needs an approved workspace connection with network reachability
and scoped authentication. Keep the two identities distinct; giving one model
both credentials cannot enforce separation between it and itself. A trusted
workflow can pass only the mission ID between role sessions. No hosted plugin,
endpoint, inter-Dot invocation or live source access was enabled here.

Rollback: remove the local client entries and their role credentials and stop
the bridge. No database migration is added; stored mission history is unchanged.
