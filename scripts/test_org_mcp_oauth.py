import asyncio
import json
import ssl
import tempfile
import time
import unittest
from unittest.mock import patch

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.testclient import TestClient

from apps.web import org_core_routes
from core.org_core import Role
from scripts.org_mcp_oauth import OAuthResource
from scripts.org_remote_mcp import build_app
from scripts.test_org_core import OrgCoreFixture
from scripts.test_org_remote_mcp import certificate, https_server


class OAuthMCPTests(OrgCoreFixture, unittest.TestCase):
    def test_customer_metadata_uses_rfc9728_path(self):
        resource = OAuthResource(
            Role.CUSTOMER_RELATIONS_MANAGER, "https://issuer.test",
            "https://staging.test/customer/mcp", "https://issuer.test/introspect",
        )
        self.assertEqual(resource.metadata_url,
                         "https://staging.test/.well-known/oauth-protected-resource/customer/mcp")
        self.assertEqual(resource.metadata()["resource"], "https://staging.test/customer/mcp")

    def configuration(self, role):
        return OAuthResource(role, "https://issuer.test",
                             f"https://{role.lower().replace('_', '-')}.sandbox.test/mcp",
                             "https://issuer.test/introspect", subject=role + "-synthetic")

    @staticmethod
    def claims(config):
        now = int(time.time())
        return {"active": True, "iss": config.issuer, "aud": config.resource,
                "iat": now - 1, "exp": now + 120, "scope": config.scope,
                "sub": config.role + "-synthetic", "token_type": "Bearer"}

    def test_claims_metadata_revocation_and_outage(self):
        config = self.configuration(Role.CEO)
        claims = self.claims(config)
        available = True

        def identity(request):
            if not available:
                return httpx.Response(503)
            self.assertEqual(str(request.url), config.introspection)
            self.assertIn(b"token=synthetic-token", request.content)
            return httpx.Response(200, json=claims)

        verifier = httpx.AsyncClient(transport=httpx.MockTransport(identity))
        app = build_app(Role.CEO, object(), oauth=config, introspection_client=verifier)
        headers = {"Authorization": "Bearer synthetic-token"}
        with TestClient(app, base_url="https://127.0.0.1:18443") as client, self.assertLogs(
                "uvicorn.error", level="INFO") as audit:
            unauthorized = client.post("/mcp")
            self.assertEqual(unauthorized.status_code, 401)
            self.assertIn(config.metadata_url, unauthorized.headers["WWW-Authenticate"])
            self.assertEqual(client.get("/.well-known/oauth-protected-resource/mcp").json()["resource"],
                             config.resource)
            self.assertEqual(client.get("/healthz").status_code, 200)
            initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}}
            mcp_headers = {**headers, "Accept": "application/json, text/event-stream"}
            self.assertEqual(client.post("/mcp", json=initialize, headers=mcp_headers).status_code, 200)
            for key, value, status in [
                ("active", False, 401), ("iss", "https://wrong.test", 401), ("aud", "other", 401),
                ("exp", int(time.time()) - 60, 401), ("exp", int(time.time()) + 901, 401),
                ("nbf", int(time.time()) + 60, 401), ("sub", "different-identity", 401),
                ("scope", "advisor24.org.filing", 403),
                ("scope", "advisor24.org.ceo advisor24.org.filing", 403),
            ]:
                with patch.dict(claims, {key: value}):
                    denied = client.post("/mcp", headers=headers)
                    self.assertEqual(denied.status_code, status, key)
            available = False
            self.assertEqual(client.post("/mcp", headers=headers).status_code, 503)
        asyncio.run(verifier.aclose())
        self.assertNotIn("synthetic-token", "\n".join(audit.output))

    def gateway(self, role, verifier):
        fixture = self

        class Backend:
            def request(self, method, path, **kwargs):
                return fixture.request(method, "/" + path, role, **kwargs)

            def get(self, path):
                return self.request("GET", path)

        return build_app(role, Backend(), oauth=self.configuration(role), introspection_client=verifier,
                         dot_pilot=True)

    def test_oauth_workflow_over_https(self):
        self.bind_fixture()
        claims = {role: self.claims(self.configuration(role)) for role in (Role.CEO, Role.FILING_MANAGER)}

        def identity(request):
            for role, data in claims.items():
                if f"token=synthetic-{role}".encode() in request.content:
                    return httpx.Response(200, json=data)
            return httpx.Response(200, json={"active": False})

        verifier = httpx.AsyncClient(transport=httpx.MockTransport(identity))
        try:
            with tempfile.TemporaryDirectory() as directory, patch.object(
                    org_core_routes, "lookup_filing_property", side_effect=lambda code, **_: {
                        "code": code, "status": "found", "specifications": {"is_published": True},
                    }):
                cert, key = certificate(directory)
                with https_server(self.gateway(Role.CEO, verifier), cert, key) as ceo_url, https_server(
                        self.gateway(Role.FILING_MANAGER, verifier), cert, key) as filing_url:
                    asyncio.run(self.workflow(ceo_url, filing_url, ssl.create_default_context(cafile=str(cert))))
        finally:
            asyncio.run(verifier.aclose())

    async def workflow(self, ceo_url, filing_url, tls):
        async def call(session, name, **args):
            result = await session.call_tool(name, args)
            self.assertFalse(result.isError, result.content)
            return result.structuredContent or json.loads(result.content[0].text)

        def connection(role):
            return httpx.AsyncClient(verify=tls, trust_env=False,
                                     headers={"Authorization": f"Bearer synthetic-{role}"})

        async with connection(Role.CEO) as c, connection(Role.FILING_MANAGER) as f:
            self.assertEqual((await f.post(ceo_url)).status_code, 401)
            self.assertEqual((await c.post(filing_url)).status_code, 401)
            self.assertEqual((await c.post(ceo_url, headers={"Authorization": "Bearer invalid"})).status_code, 401)
            async with streamable_http_client(ceo_url, http_client=c) as (cr, cw, _), streamable_http_client(
                    filing_url, http_client=f) as (fr, fw, _), ClientSession(cr, cw) as ceo, ClientSession(fr, fw) as filing:
                await ceo.initialize()
                await filing.initialize()
                self.assertEqual({t.name for t in (await ceo.list_tools()).tools}, {
                    "create_mission", "get_mission_report", "review_mission", "request_mission_revision"})
                self.assertEqual({t.name for t in (await filing.list_tools()).tools}, {
                    "list_my_missions", "get_mission_properties", "submit_filing_report"})
                self.assertTrue((await filing.call_tool("create_mission", {})).isError)
                self.assertTrue((await ceo.call_tool("list_visit_inbox", {})).isError)
                codes = ["123", "456", "789"]
                brief = dict(title="OAuth sandbox", objective="Synthetic", codes=codes, priority="normal",
                             deadline="2099-01-01T00:00:00Z", acceptance_criteria="Review all codes",
                             request_key="oauth-pilot-synthetic")
                mission = await call(ceo, "create_mission", **brief)
                self.assertEqual((await call(ceo, "create_mission", **brief))["id"], mission["id"])
                ref = {"mission_id": mission["id"]}
                listing = await call(filing, "get_mission_properties", **ref)
                self.assertEqual([item["code"] for item in listing["items"]], codes)
                self.assertTrue((await filing.call_tool("get_mission_properties", {**ref, "code": "999"})).isError)
                for version in (1, 2):
                    pending = (await call(filing, "list_my_missions"))["items"][0]
                    self.assertEqual(pending["id"], ref["mission_id"])
                    payload = dict(**ref, revision=pending["revision"], evidence={code: {} for code in codes},
                                   gaps="Synthetic gaps", advice="Verify")
                    report = await call(filing, "submit_filing_report", **payload)
                    self.assertEqual(report["version"], version)
                    self.assertTrue((await filing.call_tool("submit_filing_report", payload)).isError)
                    latest = await call(ceo, "get_mission_report", **ref)
                    self.assertEqual(latest["history"][-1]["report"], report)
                    reviewed = await call(ceo, "request_mission_revision" if version == 1 else "review_mission",
                                          **ref, revision=latest["revision"], feedback="Sandbox review")
                self.assertEqual(reviewed["status"], "accepted")
