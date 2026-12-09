"""Sandbox-only, single-role Streamable HTTP gateway."""
import argparse
import hashlib
import hmac
import logging
import os
import time
from uuid import uuid4

import uvicorn
import httpx
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from scripts.org_mcp import api_client, build_server
from scripts.org_mcp_oauth import OAuthResource, ROLE_SCOPES


log = logging.getLogger("uvicorn.error")
PILOT_TOOLS = {
    "CEO": frozenset({"create_mission", "get_mission_report", "request_mission_revision", "review_mission"}),
    "FILING_MANAGER": frozenset({"list_my_missions", "get_mission_properties", "submit_filing_report"}),
}


def build_app(role, client, token=None, *, oauth=None, introspection_client=None, requests_per_minute=120,
              dot_pilot=False, dot_staging_tools=False, allowed_tools=None, read_only=False):
    if oauth:
        if token is not None or oauth.role != role or introspection_client is None:
            raise ValueError("OAuth role configuration mismatch")
        expected = None
    else:
        if not token or len(token) < 32 or not token.isascii() or any(ch.isspace() for ch in token):
            raise ValueError("Inject a strong, independent remote credential")
        expected = hashlib.sha256(token.encode("ascii")).digest()
    if requests_per_minute < 1:
        raise ValueError("Invalid request limit")
    if dot_pilot and (not oauth or role not in PILOT_TOOLS):
        raise ValueError("Dot pilot requires OAuth and a CEO or Filing role")
    if dot_staging_tools and (dot_pilot or not oauth or not oauth.subject):
        raise ValueError("Synthetic tools require a separate subject-bound Staging OAuth connection")
    if dot_pilot:
        allowed_tools = PILOT_TOOLS[role]
    if dot_staging_tools:
        allowed_tools = {"search_staging_properties"}
        if role == "FILING_MANAGER" and os.getenv("ADVISOR24_FILING_MCP_PILOT") == "1":
            allowed_tools.add("read_staging_filing")
        if role == "CUSTOMER_RELATIONS_MANAGER":
            allowed_tools.add("create_staging_visit_request")
    downstream = build_server(role, client, remote=True, restricted=bool(oauth),
                              allowed_tools=allowed_tools, staging_tools=dot_staging_tools,
                              read_only=read_only).streamable_http_app()
    remaining = float(requests_per_minute)
    last_update = time.monotonic()

    async def app(scope, receive, send):
        nonlocal remaining, last_update
        if scope["type"] != "http":
            await downstream(scope, receive, send)
            return
        request_id = uuid4().hex
        headers = Headers(scope=scope)
        auth = headers.getlist("authorization")
        bearer = auth[0][7:] if len(auth) == 1 and auth[0][:7].lower() == "bearer " else ""
        response_headers = {"X-Request-ID": request_id, "Cache-Control": "no-store"}
        challenge = f'Bearer resource_metadata="{oauth.metadata_url}", scope="{oauth.scope}"' if oauth else "Bearer"
        status, event, extra = 200, "completed", {}
        if scope["scheme"] != "https":
            status, event = 403, "tls_required"
        elif oauth and scope["method"] == "GET" and scope["path"] in {
                "/healthz", "/.well-known/oauth-protected-resource/mcp"}:
            await JSONResponse({"status": "ok"} if scope["path"] == "/healthz" else oauth.metadata(),
                               headers=response_headers)(scope, receive, send)
            return
        elif scope["path"] != "/mcp":
            status, event = 404, "not_found"
        elif not bearer or (expected is not None and not hmac.compare_digest(
                hashlib.sha256(bearer.encode()).digest(), expected)):
            status, event = 401, "credential_rejected"
            extra["WWW-Authenticate"] = challenge
        else:
            now = time.monotonic()
            remaining = min(requests_per_minute, remaining + (now - last_update) * requests_per_minute / 60)
            last_update = now
            if remaining < 1:
                status, event = 429, "rate_limited"
                extra["Retry-After"] = str(max(1, (60 + requests_per_minute - 1) // requests_per_minute))
            else:
                remaining -= 1
                if oauth:
                    decision = await oauth.check(bearer, introspection_client)
                    if decision != "ok":
                        status = {"invalid_token": 401, "insufficient_scope": 403,
                                  "identity_unavailable": 503}[decision]
                        event = decision
                        if status in {401, 403}:
                            extra["WWW-Authenticate"] = f'{challenge}, error="{decision}"'
        if status != 200:
            log.warning("org_mcp role=%s request_id=%s event=%s status=%s", role, request_id, event, status)
            await JSONResponse({"error": event}, status_code=status,
                               headers={**response_headers, **extra})(scope, receive, send)
            return

        async def send_with_audit(message):
            if message["type"] == "http.response.start":
                log.info("org_mcp role=%s request_id=%s event=transport_response status=%s",
                         role, request_id, message["status"])
                message = {**message, "headers": [
                    (key, value) for key, value in message.get("headers", [])
                    if key.lower() not in {b"x-request-id", b"cache-control"}
                ] + [(key.lower().encode(), value.encode()) for key, value in response_headers.items()]}
            await send(message)

        # Do not expose the ingress credential to the MCP tool runtime.
        cleaned = {**scope, "headers": [(key, value) for key, value in scope["headers"]
                                        if key.lower() != b"authorization"]}
        await downstream(cleaned, receive, send_with_audit)

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", required=True, choices=tuple(ROLE_SCOPES))
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cert", required=True, help="Sandbox TLS certificate")
    parser.add_argument("--key", required=True, help="Sandbox TLS private-key path")
    parser.add_argument("--dot-pilot", action="store_true", help="Expose only the approved CEO or Filing pilot tools")
    parser.add_argument("--dot-staging-tools", action="store_true", help="Expose only the synthetic Staging tools")
    parser.add_argument("--customer-relations-plugin", action="store_true",
                        help="Expose only the private, read-only Customer Relations AI Chat tools")
    parser.add_argument("--customer-relations-api-key", action="store_true",
                        help="Use the independent Bearer API key for the Customer Relations MCP")
    args = parser.parse_args()
    if (os.getenv("ADVISOR24_REMOTE_MCP_SANDBOX") != "1"
            and not (args.customer_relations_api_key or args.customer_relations_plugin)):
        parser.error("Set ADVISOR24_REMOTE_MCP_SANDBOX=1 only in the sandbox environment")
    if args.dot_staging_tools and (os.getenv("BOT_ENVIRONMENT") != "staging" or args.dot_pilot):
        parser.error("Synthetic tools require a distinct Staging gateway")
    if args.customer_relations_plugin and (args.dot_pilot or args.dot_staging_tools
                                           or args.role != "CUSTOMER_RELATIONS_MANAGER"):
        parser.error("Customer Relations plugin requires its independent CRM role gateway")
    if args.customer_relations_api_key and (args.dot_pilot or args.dot_staging_tools
                                            or args.role != "CUSTOMER_RELATIONS_MANAGER"):
        parser.error("Customer Relations API-key mode requires its independent CRM role gateway")
    if args.customer_relations_plugin and args.customer_relations_api_key:
        parser.error("Choose OAuth plugin mode or API-key mode, not both")
    api_key = None
    if args.customer_relations_api_key:
        api_key = os.environ.get("ADVISOR24_CUSTOMER_RELATIONS_MCP_API_KEY", "")
        if not api_key:
            parser.error("Missing independent Customer Relations API key")
    if args.customer_relations_api_key:
        with api_client(args.role) as client:
            app = build_app(args.role, client, token=api_key,
                            allowed_tools={"list_ai_chat_conversations", "get_ai_chat_conversation",
                                           "get_ai_chat_demand_without_files"},
                            read_only=True)
            uvicorn.run(app, host="127.0.0.1", port=args.port,
                        ssl_certfile=args.cert, ssl_keyfile=args.key,
                        proxy_headers=False, access_log=False, limit_concurrency=32,
                        timeout_keep_alive=5)
        return
    try:
        oauth = OAuthResource(args.role, os.environ["ADVISOR24_OAUTH_ISSUER"],
                              os.environ[f"ADVISOR24_OAUTH_RESOURCE_{args.role}"],
                              os.environ["ADVISOR24_OAUTH_INTROSPECTION_URL"],
                              subject=os.environ[f"ADVISOR24_OAUTH_SUBJECT_{args.role}"])
        client_id = os.environ[f"ADVISOR24_INTROSPECTION_CLIENT_ID_{args.role}"]
        secret = os.environ[f"ADVISOR24_INTROSPECTION_CLIENT_SECRET_{args.role}"]
    except (KeyError, ValueError):
        parser.error("Missing or invalid Sandbox OAuth configuration")
    if any(oauth.resource == os.getenv(f"ADVISOR24_OAUTH_RESOURCE_{other}")
           for other in ROLE_SCOPES if other != args.role):
        parser.error("Use distinct OAuth audiences for each role")
    if any(oauth.subject == os.getenv(f"ADVISOR24_OAUTH_SUBJECT_{other}")
           for other in ROLE_SCOPES if other != args.role):
        parser.error("Use distinct OAuth subjects for each role")
    if not client_id or not secret:
        parser.error("Inject the role's introspection client credential")
    with api_client(args.role) as client:
        introspection = httpx.AsyncClient(auth=(client_id, secret), timeout=5, trust_env=False,
                                         follow_redirects=False)
        app = build_app(args.role, client, oauth=oauth, introspection_client=introspection,
                        dot_pilot=args.dot_pilot, dot_staging_tools=args.dot_staging_tools,
                        allowed_tools=(
                            {"list_ai_chat_conversations", "get_ai_chat_conversation",
                             "get_ai_chat_demand_without_files"}
                            if args.customer_relations_plugin else None))

        async def lifecycle(scope, receive, send):
            if scope["type"] == "lifespan":
                async with introspection:
                    await app(scope, receive, send)
            else:
                await app(scope, receive, send)

        uvicorn.run(lifecycle, host="127.0.0.1", port=args.port,
                    ssl_certfile=args.cert, ssl_keyfile=args.key, proxy_headers=False,
                    access_log=False, limit_concurrency=32, timeout_keep_alive=5)


if __name__ == "__main__":
    main()
