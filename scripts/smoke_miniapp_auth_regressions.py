"""Deterministic, no-network Mini App authentication regression checks.

Only synthetic bot tokens and an isolated SQLite database are used.  This
script exercises the full session endpoint so the challenge, HMAC, user
binding, replay, time checks, cookies, and error text are tested together.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi.testclient import TestClient

from scripts import smoke_miniapp_v6 as fixture
from core.db import engine, session_scope
from core.management_access import AccessDenied, Actor, challenge
from core.models import ManagementChallenge, Tenant
from core.miniapp import CSRF_COOKIE, SESSION_COOKIE, issue_launch
from core.security import encrypt_token


WRONG_TOKEN = "999999:wrong-synthetic-token"


def signed_init_data(token: str, *, user_id: str = "101", auth_date: int | None = None) -> str:
    fields = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "query_id": "AA-auth-regression",
        "user": json.dumps({"id": int(user_id), "first_name": "Advisor24"}, separators=(",", ":")),
    }
    data_check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret_key = hmac.new(token.encode("utf-8"), b"WebAppData", hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(fields)


def fresh_launch(*, feature: str = "links", subject: str = "101", expired: bool = False) -> str:
    with session_scope() as db:
        tenant = db.query(Tenant).filter_by(bot_id="miniapp_bot").one()
        token = challenge(db, tenant, "miniapp_launch", subject, {
            "feature": feature,
            "bot_id": tenant.bot_id,
            "issued_at": int(time.time()),
        })
        if expired:
            db.flush()
            row = db.get(ManagementChallenge, hashlib.sha256(token.encode()).hexdigest())
            row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        return token


def main() -> None:
    fixture.main()

    with TestClient(fixture.app) as client:
        valid = client.post("/api/miniapp/session", json={
            "feature": "links",
            "launch": fresh_launch(),
            "init_data": signed_init_data(fixture.TOKEN),
        })
        assert valid.status_code == 200
        assert SESSION_COOKIE in valid.cookies and CSRF_COOKIE in valid.cookies

        invalid_fields = parse_qs(signed_init_data(fixture.TOKEN), keep_blank_values=True)
        original_hash = invalid_fields["hash"][0]
        invalid_fields["hash"][0] = ("0" if original_hash[0] != "0" else "1") + original_hash[1:]
        invalid_signature = urlencode({key: values[0] for key, values in invalid_fields.items()})
        response = client.post("/api/miniapp/session", json={
            "feature": "links", "launch": fresh_launch(), "init_data": invalid_signature,
        })
        assert response.status_code == 401
        assert response.json()["detail"] == "هویت بله برای این مینی‌اپ معتبر نیست؛ آن را از دکمهٔ جدید همان بات در بله باز کنید."

        assert client.post("/api/miniapp/session", json={
            "feature": "links", "launch": fresh_launch(),
            "init_data": signed_init_data(WRONG_TOKEN),
        }).status_code == 401

        assert client.post("/api/miniapp/session", json={
            "feature": "links", "launch": fresh_launch(),
            "init_data": signed_init_data(fixture.TOKEN, auth_date=int(time.time()) - 121),
        }).status_code == 401

        assert client.post("/api/miniapp/session", json={
            "feature": "links", "launch": fresh_launch(),
            "init_data": signed_init_data(fixture.TOKEN, auth_date=int(time.time()) + 31),
        }).status_code == 401

        assert client.post("/api/miniapp/session", json={
            "feature": "links", "launch": fresh_launch(),
        }).status_code == 200

        assert client.post("/api/miniapp/session", json={
            "feature": "links", "launch": fresh_launch(expired=True),
            "init_data": signed_init_data(fixture.TOKEN),
        }).status_code == 401

        replay = fresh_launch()
        payload = {"feature": "links", "launch": replay, "init_data": signed_init_data(fixture.TOKEN)}
        assert client.post("/api/miniapp/session", json=payload).status_code == 200
        assert client.post("/api/miniapp/session", json=payload).status_code == 401

        assert client.post("/api/miniapp/session", json={
            "feature": "links", "launch": fresh_launch(),
            "init_data": signed_init_data(fixture.TOKEN, user_id="999"),
        }).status_code == 403

        # A challenge for one feature cannot be redeemed through another route.
        assert client.post("/api/miniapp/session", json={
            "feature": "publishing", "launch": fresh_launch(feature="links"),
            "init_data": signed_init_data(fixture.TOKEN),
        }).status_code == 403

        for feature in ("links", "publishing"):
            assert client.post("/api/miniapp/session", json={
                "feature": feature,
                "launch": fresh_launch(feature=feature),
                "init_data": signed_init_data(fixture.TOKEN),
            }).status_code == 200

        # A live poller can retain its startup token while the registry is
        # updated. A button from that poller must fail rather than weakening
        # source binding; this reproduces the suspected production mechanism.
        with session_scope() as db:
            tenant = db.query(Tenant).filter_by(bot_id="miniapp_bot").one()
            old_fingerprint = hashlib.sha256(fixture.TOKEN.encode()).digest()
            issued_url = issue_launch(db, tenant, Actor(bale_id="101"), "publishing",
                                      source_runtime_fingerprint=old_fingerprint)
        stale_runtime_launch = parse_qs(urlsplit(issued_url).query)["launch"][0]
        with session_scope() as db:
            tenant = db.query(Tenant).filter_by(bot_id="miniapp_bot").one()
            tenant.token_ciphertext = encrypt_token(WRONG_TOKEN)
        stale_response = client.post("/api/miniapp/session", json={
            "feature": "publishing", "launch": stale_runtime_launch,
            "init_data": signed_init_data(fixture.TOKEN),
        })
        assert stale_response.status_code == 401
        assert "دکمهٔ جدید همان بات" in stale_response.json()["detail"]
        with session_scope() as db:
            tenant = db.query(Tenant).filter_by(bot_id="miniapp_bot").one()
            try:
                issue_launch(db, tenant, Actor(bale_id="101"), "publishing",
                             source_runtime_fingerprint=old_fingerprint)
            except AccessDenied:
                pass
            else:
                raise AssertionError("stale poller issued a new Mini App challenge")

    print("MINIAPP_AUTH_REGRESSIONS: PASS (HMAC, token/user binding, rotation drift, time, replay, feature binding, fallback, cookies, Persian error text)")


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
        fixture.TEMP.cleanup()
