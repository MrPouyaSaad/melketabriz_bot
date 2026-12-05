import asyncio
import ipaddress
import json
import socket
import ssl
import tempfile
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import httpx
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.testclient import TestClient

from apps.web import org_core_routes
from core.org_core import Role
from scripts.org_remote_mcp import build_app
from scripts.test_org_core import OrgCoreFixture


def certificate(directory):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Advisor24 Sandbox")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(private_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False).sign(private_key, hashes.SHA256()))
    cert_path, key_path = Path(directory) / "cert.pem", Path(directory) / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return cert_path, key_path


@contextmanager
def https_server(app, cert, key):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, ssl_certfile=str(cert), ssl_keyfile=str(key),
                                               log_config=None, access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            if not server.started:
                raise RuntimeError("Sandbox HTTPS listener did not start")
            yield f"https://127.0.0.1:{port}/mcp"
        finally:
            server.should_exit = True
            thread.join(5)
            if thread.is_alive():
                raise RuntimeError("Sandbox HTTPS listener did not stop")


class RemoteMCPTests(OrgCoreFixture, unittest.TestCase):
    def gateway(self, role, limit=120):
        fixture = self

        class Backend:
            def request(self, method, path, **kwargs):
                return fixture.request(method, "/" + path, role, **kwargs)

            def get(self, path):
                return self.request("GET", path)

        return build_app(role, Backend(), self.remote_token(role), requests_per_minute=limit)

    @staticmethod
    def remote_token(role):
        return "synthetic-ingress-token-only-for-" + role

    def test_tls_identity_throttle_and_safe_audit(self):
        app = self.gateway(Role.CEO, limit=1)
        secret = self.remote_token(Role.CEO)
        valid = {"Authorization": "Bearer " + secret}
        wrong = {"Authorization": "Bearer " + self.remote_token(Role.FILING_MANAGER)}
        with TestClient(app) as client, self.assertLogs("uvicorn.error", level="INFO") as audit:
            self.assertEqual(client.post("http://testserver/mcp", headers=valid).status_code, 403)
            self.assertEqual(client.post("https://testserver/mcp", headers=wrong).status_code, 401)
            self.assertNotIn(client.get("https://testserver/mcp", headers=valid).status_code, {401, 403, 429})
            denied = client.get("https://testserver/mcp", headers=valid)
            self.assertEqual(denied.status_code, 429)
            self.assertIn("X-Request-ID", denied.headers)
        self.assertNotIn(secret, "\n".join(audit.output))
        self.assertNotIn(wrong["Authorization"], "\n".join(audit.output))
        self.assertIn("credential_rejected", "\n".join(audit.output))
        self.assertIn("rate_limited", "\n".join(audit.output))

    def test_https_workflow(self):
        self.bind_fixture()
        with tempfile.TemporaryDirectory() as directory, patch.object(
                org_core_routes, "lookup_filing_property", side_effect=lambda code, **_: {
                    "code": code, "status": "found", "specifications": {"is_published": True},
                }):
            cert, key = certificate(directory)
            with https_server(self.gateway(Role.CEO), cert, key) as ceo_url, https_server(
                    self.gateway(Role.FILING_MANAGER), cert, key) as filing_url:
                asyncio.run(self.workflow(ceo_url, filing_url, ssl.create_default_context(cafile=str(cert))))

    async def workflow(self, ceo_url, filing_url, tls):
        async def call(session, tool, **payload):
            result = await session.call_tool(tool, payload)
            self.assertFalse(result.isError, result.content)
            return result.structuredContent or json.loads(result.content[0].text)

        def client(role):
            return httpx.AsyncClient(verify=tls, trust_env=False,
                                     headers={"Authorization": "Bearer " + self.remote_token(role)})

        async with client(Role.CEO) as c, client(Role.FILING_MANAGER) as f:
            self.assertEqual((await f.post(ceo_url)).status_code, 401)
            self.assertEqual((await c.post(filing_url)).status_code, 401)
            async with streamable_http_client(ceo_url, http_client=c) as (cr, cw, _), streamable_http_client(
                    filing_url, http_client=f) as (fr, fw, _), ClientSession(cr, cw) as ceo, ClientSession(fr, fw) as filing:
                await ceo.initialize()
                await filing.initialize()
                self.assertEqual({t.name for t in (await ceo.list_tools()).tools}, {
                    "create_mission", "list_missions", "get_mission_report", "review_mission",
                    "request_mission_revision", "create_specialist_mission"})
                self.assertEqual({t.name for t in (await filing.list_tools()).tools}, {
                    "list_my_missions", "get_mission_properties", "submit_filing_report", "update_mission_progress"})
                self.assertTrue((await filing.call_tool("review_mission", {})).isError)
                codes = ["123", "456", "789"]
                mission = await call(ceo, "create_mission", title="Sandbox", objective="Review listings",
                                     deadline="2099-01-01T00:00:00Z", codes=codes,
                                     priority="normal", acceptance_criteria="Review all three")
                ref = {"mission_id": mission["id"]}
                result = await call(filing, "get_mission_properties", **ref)
                self.assertEqual([item["code"] for item in result["items"]], codes)
                for version in (1, 2):
                    pending = (await call(filing, "list_my_missions"))["items"][0]
                    self.assertEqual(pending["id"], ref["mission_id"])
                    running = await call(filing, "update_mission_progress", **ref,
                                         revision=pending["revision"], status="running")
                    payload = dict(**ref, revision=running["revision"], evidence={code: {} for code in codes},
                                   gaps="Synthetic", advice="Confirm open checks")
                    report = await call(filing, "submit_filing_report", **payload)
                    self.assertEqual(report["version"], version)
                    self.assertTrue((await filing.call_tool("submit_filing_report", payload)).isError)
                    latest = await call(ceo, "get_mission_report", **ref)
                    self.assertEqual(latest["history"][-1]["report"], report)
                    final = await call(ceo, "request_mission_revision" if version == 1 else "review_mission",
                                       **ref, revision=latest["revision"], feedback="Sandbox review")
                self.assertEqual(final["status"], "accepted")
