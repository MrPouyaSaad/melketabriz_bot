# MT-AGENT-04 — OAuth Sandbox handoff

The CLI replaces the static ingress token from [MT-AGENT-03](mt-agent-03.md)
with OAuth resource-server validation. The static path exists only in the
in-process compatibility tests; it is not an option in the sandbox launcher.
No authorization server, real token, external connector, tunnel or deployment
is created here.

## Infrastructure contract

Use the organization's existing authorized OAuth/OIDC provider. No qualifying
provider or introspection integration was identified in this checkout. The
provider must support OAuth 2.1 authorization code with PKCE S256 for the MCP
client, discovery and its approved client registration mechanism, RFC 8707
resource targeting, and HTTPS RFC 7662 introspection with client-secret Basic.
Introspection must return active, iss, aud, exp, iat, scope, token_type and sub.
Use active checks that reflect revocation, not just JWT signature validation.
Each role has a separate canonical HTTPS resource URL ending in /mcp and a
distinct grant: advisor24.org.ceo or advisor24.org.filing. The IdP must enforce
these assignments per principal; do not give the same identity both grants
if separation is required. This server rejects multi-role tokens, mixed
audiences, issuers other than the pinned issuer, non-Bearer tokens and tokens
with lifetimes greater than five minutes. No positive introspection cache is
used. Introspection failure returns 503; no authorization fallback is used.

Expose the per-role OAuth protected resource metadata at
`/.well-known/oauth-protected-resource/mcp`. It identifies the canonical
resource, issuer and required scope. The issuer, not this gateway, hosts
authorization, token and revocation endpoints. The inbound OAuth token is never
forwarded to Advisor24; the existing independent internal role bearer remains
injected from the server environment or Secret Manager.

## Start, verify, and stop (sandbox only)

Provision an isolated Advisor24 API/DB and synthetic Owner binding. Install
`requirements-org-mcp.txt`. Inject `ADVISOR24_REMOTE_MCP_SANDBOX=1`,
`ADVISOR24_ORG_MCP_ORIGIN`, and the corresponding
`ADVISOR24_ORG_TOKEN_<ROLE>` from the isolated runtime. Inject:

- `ADVISOR24_OAUTH_ISSUER` and `ADVISOR24_OAUTH_INTROSPECTION_URL`.
- `ADVISOR24_OAUTH_RESOURCE_CEO` and `ADVISOR24_OAUTH_RESOURCE_FILING_MANAGER`
  as the externally advertised sandbox URLs (never a production URL).
- `ADVISOR24_INTROSPECTION_CLIENT_ID_<ROLE>` and
  `ADVISOR24_INTROSPECTION_CLIENT_SECRET_<ROLE>`, one scoped introspection
  client per deployment role. Keep these out of shell history, commits and logs.

With the sandbox TLS certificate/key paths in `$sandboxCert` and `$sandboxKey`:

```powershell
.\.venv\Scripts\python.exe -m scripts.org_remote_mcp --dot-pilot --role CEO --port 18443 --cert $sandboxCert --key $sandboxKey
.\.venv\Scripts\python.exe -m scripts.org_remote_mcp --dot-pilot --role FILING_MANAGER --port 18444 --cert $sandboxCert --key $sandboxKey
```

The loopback paths are `https://127.0.0.1:18443/mcp` and
`https://127.0.0.1:18444/mcp`. `GET /healthz` is process liveness, not
readiness or proof of IdP/API connectivity. The [proxy example](../../deploy/nginx/org-mcp-sandbox.conf.example)
provides HTTPS on both hops, pinned upstream CA and explicit backend DNS SAN,
edge throttling and bounded request bodies. Render one virtual host per role,
substitute the real sandbox values and run nginx -t before any activation.
It has not been loaded or activated. Gateway auditing records request ID,
role, event and HTTP status, never Authorization or report data. Throttle
state is per process; the proxy also limits pre-auth traffic. Stop each process
with Ctrl+C; no schema migration is needed.

## Tools and end-to-end workflow

Use `--dot-pilot` for MT-DOT-CONNECT-01. It requires OAuth and limits server
registration to the seven tools below. Reuse a stable `request_key` for each
synthetic mission so a repeated create call returns the same mission ID.

CEO: create_mission, get_mission_report, request_mission_revision, review_mission
(accept). Filing: list_my_missions, get_mission_properties, submit_filing_report.
On a queued or returned mission, submit starts it through the existing progress
API and then submits against the new revision. These are two existing API
operations, not one transaction. If report submission fails after start, read
the current revision from list_my_missions and retry from running. All reports
retain the same mission ID. None of the organization tools publish or change a listing.

```powershell
.\.venv\Scripts\python.exe -m unittest scripts.test_org_mcp_oauth scripts.test_org_remote_mcp scripts.test_org_mcp scripts.test_org_core scripts.test_ai_chat_crm scripts.test_ai_chat_reporting
```

## External connection gates

1. Confirm which existing IdP meets the contract and configure the two grants
   against an approved sandbox. Validate the discovery and revocation behavior.
2. [ChatGPT Web](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt):
   in the eligible Workspace, an authorized administrator/developer can use
   Plugins → Add custom MCP server, choose an approved reachable HTTPS URL
   or eligible Secure MCP Tunnel, and select OAuth. Add each role separately,
   sign in as its sandbox identity, scan tools and test authorized and denied
   calls before sharing anything. Full write support requires eligible
   Business or Enterprise/Edu and workspace permissions; Pro read/fetch is insufficient.
3. [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)
   requires OpenAI Platform tunnel permissions and a tunnel ID, a runtime API
   credential, and association with the target ChatGPT Workspace. It is not
   Cloudflare Tunnel. `tunnel-client` was not found on the current PATH; no
   enrollment, credentials, Workspace permissions or route mapping were verified.
   If available, prefer it over public ingress, and verify the client-facing
   resource URL matches IdP audience.
4. [Dot](https://learn.chatgpt.com/docs/dots/controls) is a separate test: verify
   the intended Dot has the enabled plugin, correct connected identity and
   approved actions, then run sandbox calls for each role. A successful Web
   scan does not establish Dot access or inter-Dot invocation.
