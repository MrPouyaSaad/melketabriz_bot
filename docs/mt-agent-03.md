# MT-AGENT-03 — Sandbox Streamable HTTP

For the current OAuth launcher and configuration, use [MT-AGENT-04](mt-agent-04.md).
The static-token launch instructions below describe the original implementation.

Tested SDK: MCP Python 1.30.0. The new HTTP entry uses the same tool-to-REST
mapping as stdio. No mission, inventory, CRM or Reporter business logic changes.

| Role | Sandbox URL (loopback) | Tools |
| --- | --- | --- |
| CEO | `https://127.0.0.1:18443/mcp` | create_mission, list_missions, get_mission_report, review_mission, request_mission_revision |
| FILING_MANAGER | `https://127.0.0.1:18444/mcp` | list_my_missions, get_mission_properties, submit_filing_report, update_mission_progress |

`review_mission` accepts a submitted revision; `request_mission_revision`
returns it for correction. Use the current mission revision for writes.
No listing publication or modification tools are registered.

## Start and stop

1. Use a separate local Advisor24 sandbox API and isolated database with a
   synthetic owner binding. Do not point either process at production.
2. Install `requirements-org-mcp.txt` in the development environment. Provision a
   TLS certificate with a loopback IP SAN and its private key outside the repository.
   Trust the sandbox certificate in the test client; do not disable certificate verification.
3. Inject `ADVISOR24_REMOTE_MCP_SANDBOX=1` and
   `ADVISOR24_ORG_MCP_ORIGIN` (the sandbox API HTTP loopback origin, default
   `http://127.0.0.1:8080`). For each role process, inject the corresponding
   `ADVISOR24_REMOTE_MCP_TOKEN_<ROLE>` and `ADVISOR24_ORG_TOKEN_<ROLE>` via
   Environment or Secret Manager. Generate four distinct random credentials;
   give clients only the corresponding remote token, never the REST credential.
4. Run these in separate terminals, with `$sandboxCert` and `$sandboxKey` pointing
   to the certificate and key files:

```powershell
.\.venv\Scripts\python.exe -m scripts.org_remote_mcp --role CEO --port 18443 --cert $sandboxCert --key $sandboxKey
.\.venv\Scripts\python.exe -m scripts.org_remote_mcp --role FILING_MANAGER --port 18444 --cert $sandboxCert --key $sandboxKey
```

Stop each with Ctrl+C. Removing the entry points or stopping the services requires
no schema rollback. Revoke or rotate sandbox credentials if they were distributed.
No external ingress, service unit or tunnel is provisioned by this change.

Every HTTPS MCP request needs its role's `Authorization: Bearer` credential.
The gateway removes the credential before dispatch; API authorization separately
checks that the internal credential resolves to the configured role. The default
in-memory bucket allows a burst of 120 requests and refills at 120/min per role
process; 429 includes Retry-After. It is not a distributed or pre-auth edge limit.
Audit logs include event, role, HTTP status and request ID, never headers, tokens,
or tool payloads. HTTP status captures transport outcomes, not MCP tool success.

## Acceptance suite

```powershell
.\.venv\Scripts\python.exe -m unittest scripts.test_org_remote_mcp scripts.test_org_mcp scripts.test_org_core scripts.test_ai_chat_crm scripts.test_ai_chat_reporting
```

The remote test starts and stops two actual HTTPS listeners on ephemeral loopback
ports with a temporary certificate. It uses a synthetic REST data fixture and
checks tool discovery, crossed credentials, role isolation, report replay,
correction and acceptance. A separate test checks TLS-required, 429 and audit redaction.

## ChatGPT Web and Dot

See [Connecting custom MCP servers in ChatGPT](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt).
ChatGPT Web requires a reachable HTTPS endpoint or an eligible Secure MCP Tunnel,
workspace permission, and compatible authentication. This implementation verifies
static role Bearer only; it does not provide OAuth. The local loopback URL and
test certificate are not usable directly from ChatGPT Cloud. Use a Workspace-approved
authenticated connection that can supply the correct role credential, or add a
role-scoped OAuth gateway if the connector requires OAuth. Do not remove authentication.
Full web write support depends on Business or Enterprise/Edu permissions; Pro
read/fetch access alone is insufficient. Workspace eligibility, transport access
and the actual Dot tool catalog must be tested separately. Neither ChatGPT Web
nor Dot nor autonomous inter-Dot execution was tested here.
