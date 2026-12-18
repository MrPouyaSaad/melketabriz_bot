"""Real isolated Keycloak smoke tests for AI Chat CRM (disposable realm only).

Run only against a temporary Keycloak container, never the production instance.
The script creates the dedicated realm from the secret-free template, creates
synthetic test users, runs real OIDC flows, and prints a secret-free result.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import time
from urllib.parse import parse_qs, urlsplit

import requests

from ai_chat.core.ai_chat_crm_auth import (
    CRM_REALM,
    ROLE_ADVISOR,
    ROLE_MANAGER,
    PanelOIDCConfig,
    OIDCClient,
    OIDCError,
    authorize_panel_role,
    build_panel_config,
    roles_from_claims,
)
from scripts.ai_chat_crm_keycloak import (
    REALM_NAME,
    KeycloakAdmin,
    load_template,
    render_realm,
)

FORM_ACTION = re.compile(r"<form[^>]*action=\"([^\"]+)\"", re.IGNORECASE)
INPUT_TAG = re.compile(r"<input\b[^>]*>", re.IGNORECASE)
ATTR = re.compile(r'([a-zA-Z0-9_-]+)="([^"]*)"')


def parse_form(page: str) -> tuple[str, dict]:
    match = FORM_ACTION.search(page)
    if not match:
        raise RuntimeError("login form not found")
    action = html.unescape(match.group(1))
    form_html = page[match.end():]
    end = form_html.lower().find("</form>")
    if end != -1:
        form_html = form_html[:end]
    hidden = {}
    for tag in INPUT_TAG.findall(form_html):
        attrs = dict(ATTR.findall(tag))
        if attrs.get("type") == "hidden" and attrs.get("name"):
            hidden[attrs["name"]] = html.unescape(attrs.get("value", ""))
    return action, hidden


def totp_code(secret: str, now: float | None = None, *, raw_key: bool = False) -> str:
    if raw_key:
        key = secret.encode("utf-8")
    else:
        key = base64.b32decode(secret.upper() + "=" * ((8 - len(secret) % 8) % 8))
    counter = int((now or time.time()) // 30)
    digest = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = (int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF) % 1_000_000
    return f"{value:06d}"


def _page_debug(page: requests.Response) -> dict:
    visible = re.sub(r"<script.*?</script>|<style.*?</style>", " ", page.text, flags=re.S | re.I)
    visible = re.sub(r"<[^>]+>", " ", visible)
    visible = re.sub(r"\s+", " ", visible).strip()
    return {
        "status": page.status_code,
        "path": urlsplit(page.url).path,
        "has_login": 'name="password"' in page.text,
        "has_otp": 'name="otp"' in page.text,
        "has_required": "required action" in page.text.lower() or "kc-passwd-update-form" in page.text or "totpsecret" in page.text.lower() or "kc-totp-secret-key" in page.text,
        "error": "error" in visible.lower(),
        "text": visible[:180],
    }


def complete_login(oidc: OIDCClient, username: str, password: str, totp_secret: str | None = None, otp_override: str | None = None) -> dict:
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    url = oidc.authorization_url(state=state, nonce=nonce, code_challenge=challenge)
    session = requests.Session()
    page = session.get(url, allow_redirects=True, timeout=20)
    result = {"status": page.status_code, "code": None, "stage": "login", "verifier": verifier, "nonce": nonce, "state": state}
    if "name=\"password\"" not in page.text:
        result["stage"] = "no_login_form"
        result["debug"] = _page_debug(page)
        return result
    action, hidden = parse_form(page.text)
    response = session.post(
        action,
        data={**hidden, "username": username, "password": password},
        allow_redirects=False,
        timeout=20,
    )
    if response.status_code in {301, 302, 303}:
        location = response.headers.get("Location", "")
        if location.startswith(oidc.config.redirect_uri):
            code = parse_qs(urlsplit(location).query).get("code", [None])[0]
            result.update(stage="code", code=code, status=response.status_code)
            return result
        # Follow intermediate login-actions redirect once.
        page = session.get(location, allow_redirects=True, timeout=20)
    else:
        page = response
        result["status"] = response.status_code
    result["debug"] = _page_debug(page)
    if page.status_code == 200 and re.search(r'name="otp"', page.text, re.IGNORECASE):
        result["stage"] = "otp"
        if not totp_secret and otp_override is None:
            return result
        action, hidden = parse_form(page.text)
        otp_response = session.post(
            action,
            data={**hidden, "otp": otp_override if otp_override is not None else totp_code(totp_secret, raw_key=True)},
            allow_redirects=False,
            timeout=20,
        )
        location = otp_response.headers.get("Location", "")
        if otp_response.status_code in {301, 302, 303} and location.startswith(oidc.config.redirect_uri):
            code = parse_qs(urlsplit(location).query).get("code", [None])[0]
            result.update(stage="code", code=code, status=otp_response.status_code)
            return result
        result.update(stage="otp_failed", status=otp_response.status_code)
        return result
    if page.status_code == 200 and (
        "required action" in page.text.lower()
        or "update password" in page.text.lower()
        or "password-new" in page.text
        or "kc-passwd-update-form" in page.text
        or "totpsecret" in page.text.lower()
        or "kc-totp-secret-key" in page.text
    ):
        result["stage"] = "required_action"
        return result
    if page.status_code == 200 and ("invalid username or password" in page.text.lower() or "account is disabled" in page.text.lower() or "temporarily disabled" in page.text.lower()):
        result["stage"] = "credentials_rejected"
        return result
    result["stage"] = "unknown"
    return result


def admin_request(admin: KeycloakAdmin, method: str, path: str, **kwargs):
    return admin.session.request(method, admin._url(path), timeout=20, **kwargs)


def create_test_user(admin: KeycloakAdmin, username: str, password: str, role: str, *, totp: bool = False, required_actions=None) -> tuple[str, str | None]:
    actions = list(required_actions or [])
    secret = "".join(secrets.choice("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVW1234567890") for _ in range(20)) if totp else None
    credentials = []
    if secret:
        credentials.append(
            {
                "type": "otp",
                "userLabel": "smoke-totp",
                "secretData": json.dumps({"value": secret}),
                "credentialData": json.dumps(
                    {
                        "subType": "totp",
                        "digits": 6,
                        "counter": 0,
                        "algorithm": "HmacSHA1",
                        "period": 30,
                    }
                ),
            }
        )
    payload = {
        "username": username,
        "enabled": True,
        "emailVerified": False,
        "requiredActions": actions,
    }
    if credentials:
        payload["credentials"] = credentials
    response = admin.session.post(admin._url("/users"), json=payload, timeout=20)
    if response.status_code not in {201, 204}:
        raise RuntimeError("cannot create test user")
    user = admin.find_user(username)
    if not user:
        raise RuntimeError("test user not found")
    user_id = user["id"]
    reset = admin.session.put(
        admin._url(f"/users/{user_id}/reset-password"),
        json={"type": "password", "value": password, "temporary": bool(required_actions)},
        timeout=20,
    )
    if reset.status_code not in {204, 205}:
        raise RuntimeError("cannot set test password")
    user_rep = admin.session.get(admin._url(f"/users/{user_id}"), timeout=20).json()
    user_rep["requiredActions"] = list(actions)
    update_user = admin.session.put(admin._url(f"/users/{user_id}"), json=user_rep, timeout=20)
    if update_user.status_code not in {204, 205}:
        raise RuntimeError("cannot set required actions")
    admin.assign_realm_role(user_id, role)
    return user_id, secret


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default=os.environ.get("KEYCLOAK_ADMIN_BASE_URL", "http://127.0.0.1:18180"))
    parser.add_argument("--username", default=os.environ.get("KEYCLOAK_ADMIN_USERNAME", "smokeadmin"))
    parser.add_argument("--password", default=os.environ.get("KEYCLOAK_ADMIN_PASSWORD", ""))
    parser.add_argument("--template", default=str(load_template.__globals__["TEMPLATE_PATH"]))
    args = parser.parse_args()
    if not args.password:
        raise SystemExit("admin password is required in the environment")
    results: dict[str, dict] = {}

    def record(name: str, passed: bool, note: str = ""):
        results[name] = {"pass": bool(passed), "note": note}

    admin = KeycloakAdmin(args.server, args.username, args.password)
    if admin.realm_exists():
        admin.delete_realm()
    client_secrets = {
        "AI_CHAT_CRM_MANAGER_CLIENT_SECRET": secrets.token_urlsafe(32),
        "AI_CHAT_CRM_ADVISOR_CLIENT_SECRET": secrets.token_urlsafe(32),
        "AI_CHAT_CRM_SUPERADMIN_CLIENT_SECRET": secrets.token_urlsafe(32),
    }
    template = load_template()
    payload = render_realm(template, client_secrets)
    admin.create_realm(payload)
    record("realm_created_isolated", admin.realm_exists() and REALM_NAME == CRM_REALM)

    realm = admin.session.get(admin._url(""), timeout=20).json()
    record("registration_disabled", realm.get("registrationAllowed") is False)
    record("brute_force_enabled", realm.get("bruteForceProtected") is True and realm.get("failureFactor") == 5)
    record("totp_policy", realm.get("otpPolicyType") == "totp")
    record("refresh_rotation", realm.get("revokeRefreshToken") is True and realm.get("refreshTokenMaxReuse") == 0)
    record("events_enabled", realm.get("eventsEnabled") is True and realm.get("adminEventsEnabled") is True)
    record("password_policy", "length(12)" in str(realm.get("passwordPolicy", "")))

    clients_response = admin.session.get(admin._url("/clients"), timeout=20).json()
    clients = {item["clientId"]: item for item in clients_response}
    expected = {
        "advisor24-ai-chat-crm-manager": ("https://axis-m4.advisor24.ir/auth/callback", True),
        "advisor24-ai-chat-crm-advisor": ("https://orbit-c9.advisor24.ir/auth/callback", True),
        "advisor24-ai-chat-crm-superadmin": ("https://nexus-k7.advisor24.ir/auth/callback", False),
    }
    clients_ok = True
    for client_id, (redirect_uri, enabled) in expected.items():
        item = clients.get(client_id)
        if not item:
            clients_ok = False
            continue
        attrs = item.get("attributes") or {}
        if (
            item.get("enabled") is not enabled
            or item.get("publicClient") is not False
            or item.get("redirectUris") != [redirect_uri]
            or any("*" in uri for uri in item.get("redirectUris", []))
            or attrs.get("pkce.code.challenge.method") != "S256"
            or item.get("standardFlowEnabled") is not enabled
            or item.get("implicitFlowEnabled") is True
            or item.get("directAccessGrantsEnabled") is True
        ):
            clients_ok = False
    record("clients_exact_pkce_confidential", clients_ok)
    roles = {item["name"] for item in admin.session.get(admin._url("/roles"), timeout=20).json()}
    record("roles_present", {ROLE_MANAGER, ROLE_ADVISOR, "AI_CHAT_CRM_SUPER_ADMIN"} <= roles)
    actions = {item["providerId"]: item for item in admin.session.get(admin._url("/authentication/required-actions"), timeout=20).json()}
    record("totp_required_action_available", "CONFIGURE_TOTP" in actions and actions["CONFIGURE_TOTP"].get("enabled") is True)

    issuer = f"{args.server.rstrip('/')}/realms/{CRM_REALM}"
    env = {
        "BOT_ENVIRONMENT": "test",
        "AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "AI_CHAT_CRM_MANAGER_OIDC_ISSUER": issuer,
        "AI_CHAT_CRM_MANAGER_OIDC_CLIENT_ID": "advisor24-ai-chat-crm-manager",
        "AI_CHAT_CRM_MANAGER_OIDC_CLIENT_SECRET": client_secrets["AI_CHAT_CRM_MANAGER_CLIENT_SECRET"],
        "AI_CHAT_CRM_MANAGER_OIDC_REDIRECT_URI": "https://axis-m4.advisor24.ir/auth/callback",
        "AI_CHAT_CRM_ADVISOR_OIDC_ISSUER": issuer,
        "AI_CHAT_CRM_ADVISOR_OIDC_CLIENT_ID": "advisor24-ai-chat-crm-advisor",
        "AI_CHAT_CRM_ADVISOR_OIDC_CLIENT_SECRET": client_secrets["AI_CHAT_CRM_ADVISOR_CLIENT_SECRET"],
        "AI_CHAT_CRM_ADVISOR_OIDC_REDIRECT_URI": "https://orbit-c9.advisor24.ir/auth/callback",
    }
    manager_oidc = OIDCClient(build_panel_config("manager", env), env=env)
    advisor_oidc = OIDCClient(build_panel_config("advisor", env), env=env)

    strong_pw = "Smoke!" + secrets.token_urlsafe(14) + "9aA"
    manager_id, manager_totp = create_test_user(admin, "smoke-manager", strong_pw, ROLE_MANAGER, totp=True)
    record("test_totp_credential_provisioned", bool(manager_totp))
    strong_pw_advisor = "Smoke!" + secrets.token_urlsafe(14) + "9aA"
    advisor_id, advisor_totp = create_test_user(admin, "smoke-advisor", strong_pw_advisor, ROLE_ADVISOR, totp=True)
    record("advisor_totp_credential_provisioned", bool(advisor_totp))

    wrong_pw_pw = "Wrong!" + secrets.token_urlsafe(14) + "9aA"
    create_test_user(admin, "smoke-wrongpw", wrong_pw_pw, ROLE_MANAGER)
    wrong = complete_login(manager_oidc, "smoke-wrongpw", "Wrong-Password-123!")
    record("wrong_password_rejected", wrong["code"] is None and wrong["stage"] == "credentials_rejected", wrong["stage"])

    wrong_totp_pw = "Wrong!" + secrets.token_urlsafe(14) + "9aA"
    _, wrong_totp_secret = create_test_user(admin, "smoke-wrongtotp", wrong_totp_pw, ROLE_MANAGER, totp=True)
    wrong_code = totp_code(wrong_totp_secret, raw_key=True)
    wrong_totp = complete_login(
        manager_oidc, "smoke-wrongtotp", wrong_totp_pw, wrong_totp_secret,
        otp_override="999999" if wrong_code != "999999" else "000000",
    )
    record("wrong_totp_rejected", wrong_totp["code"] is None and wrong_totp["stage"] in {"otp_failed", "otp", "credentials_rejected"}, wrong_totp["stage"])

    manager_login = complete_login(manager_oidc, "smoke-manager", strong_pw, manager_totp)
    manager_tokens = None
    try:
        if manager_login["code"]:
            manager_tokens = manager_oidc.exchange_code(
                code=manager_login["code"], code_verifier=manager_login["verifier"], nonce=manager_login["nonce"]
            )
            record("manager_login_with_totp", authorize_panel_role("manager", manager_tokens.claims))
        else:
            record("manager_login_with_totp", False, manager_login["stage"])
    except OIDCError as exc:
        record("manager_login_with_totp", False, str(exc))
    if manager_tokens:
        roles_claims = roles_from_claims(manager_tokens.claims)
        record("manager_role_claim", ROLE_MANAGER in roles_claims)
        record("manager_denied_advisor_panel", not authorize_panel_role("advisor", manager_tokens.claims))
        introspected = manager_oidc.introspect(manager_tokens.access_token)
        record(
            "keycloak_introspection_active_roles",
            bool(introspected and introspected.get("active") is True and authorize_panel_role("manager", introspected)),
            "introspection includes realm_access roles" if introspected and authorize_panel_role("manager", introspected) else "missing roles",
        )
        raw_refresh = requests.post(
            manager_oidc._endpoint("token_endpoint"),
            data={
                "grant_type": "refresh_token",
                "refresh_token": manager_tokens.refresh_token,
                "client_id": "advisor24-ai-chat-crm-manager",
                "client_secret": client_secrets["AI_CHAT_CRM_MANAGER_CLIENT_SECRET"],
            },
            timeout=15,
        )
        rotated = raw_refresh.json() if raw_refresh.status_code == 200 else {}
        reuse = requests.post(
            manager_oidc._endpoint("token_endpoint"),
            data={
                "grant_type": "refresh_token",
                "refresh_token": manager_tokens.refresh_token,
                "client_id": "advisor24-ai-chat-crm-manager",
                "client_secret": client_secrets["AI_CHAT_CRM_MANAGER_CLIENT_SECRET"],
            },
            timeout=15,
        )
        record("refresh_token_rotation", raw_refresh.status_code == 200 and reuse.status_code == 400)
        if rotated.get("refresh_token"):
            manager_oidc.revoke(rotated["refresh_token"])
            revoked_refresh = requests.post(
                manager_oidc._endpoint("token_endpoint"),
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": rotated["refresh_token"],
                    "client_id": "advisor24-ai-chat-crm-manager",
                    "client_secret": client_secrets["AI_CHAT_CRM_MANAGER_CLIENT_SECRET"],
                },
                timeout=15,
            )
            record("token_revocation", revoked_refresh.status_code == 400)
            admin.logout_user(manager_id)
            revoked_access = manager_oidc.introspect(manager_tokens.access_token)
            record("admin_logout_invalidates_token", revoked_access is None)
        else:
            record("token_revocation", False)
            record("admin_logout_invalidates_token", False)

    advisor_login = complete_login(advisor_oidc, "smoke-advisor", strong_pw_advisor, advisor_totp)
    advisor_tokens = None
    try:
        if advisor_login["code"]:
            advisor_tokens = advisor_oidc.exchange_code(
                code=advisor_login["code"], code_verifier=advisor_login["verifier"], nonce=advisor_login["nonce"]
            )
            record("advisor_login_with_totp", authorize_panel_role("advisor", advisor_tokens.claims))
            record("advisor_denied_manager_panel", not authorize_panel_role("manager", advisor_tokens.claims))
        else:
            record("advisor_login_with_totp", False, advisor_login["stage"])
            record("advisor_denied_manager_panel", False)
    except OIDCError as exc:
        record("advisor_login_with_totp", False, str(exc))
        record("advisor_denied_manager_panel", False)
    # An advisor account authenticating through the manager client still gets a
    # code at Keycloak; the CRM backend must reject its role.
    cross_pw = "Cross!" + secrets.token_urlsafe(14) + "9aA"
    _, cross_totp = create_test_user(admin, "smoke-cross-advisor", cross_pw, ROLE_ADVISOR, totp=True)
    cross_login = complete_login(manager_oidc, "smoke-cross-advisor", cross_pw, cross_totp)
    if cross_login["code"]:
        try:
            cross_tokens = manager_oidc.exchange_code(
                code=cross_login["code"],
                code_verifier=cross_login["verifier"],
                nonce=cross_login["nonce"],
            )
            record(
                "cross_panel_role_rejected_by_backend",
                not authorize_panel_role("manager", cross_tokens.claims),
                "advisor code exchanged for manager client; backend rejected role",
            )
        except OIDCError:
            record("cross_panel_role_rejected_by_backend", False, "exchange failed")
    else:
        record("cross_panel_role_rejected_by_backend", False, cross_login["stage"])

    # Account disable invalidates introspection and refresh.
    if advisor_tokens:
        admin.set_enabled(advisor_id, False)
        disabled_introspection = advisor_oidc.introspect(advisor_tokens.access_token)
        disabled_refresh = requests.post(
            advisor_oidc._endpoint("token_endpoint"),
            data={
                "grant_type": "refresh_token",
                "refresh_token": advisor_tokens.refresh_token,
                "client_id": "advisor24-ai-chat-crm-advisor",
                "client_secret": client_secrets["AI_CHAT_CRM_ADVISOR_CLIENT_SECRET"],
            },
            timeout=15,
        )
        record(
            "account_disable_blocks_tokens",
            disabled_introspection is None and disabled_refresh.status_code == 400,
        )
    else:
        record("account_disable_blocks_tokens", False)

    # Required actions on bootstrap user: must change password and configure TOTP.
    boot_pw = "Boot!" + secrets.token_urlsafe(14) + "9aA"
    create_test_user(
        admin,
        "smoke-bootstrap",
        boot_pw,
        ROLE_ADVISOR,
        required_actions=["UPDATE_PASSWORD", "CONFIGURE_TOTP"],
    )
    boot = complete_login(advisor_oidc, "smoke-bootstrap", boot_pw)
    record("bootstrap_forces_password_and_totp", boot["code"] is None and boot["stage"] == "required_action", json.dumps(boot.get("debug", {}), ensure_ascii=False))

    # Brute force: five wrong passwords must lock the account temporarily.
    lock_pw = "Lock!" + secrets.token_urlsafe(14) + "9aA"
    create_test_user(admin, "smoke-lock", lock_pw, ROLE_ADVISOR)
    for _ in range(5):
        complete_login(advisor_oidc, "smoke-lock", "Definitely-Wrong-123!")
    locked = complete_login(advisor_oidc, "smoke-lock", lock_pw)
    record("brute_force_locks_account", locked["code"] is None, locked["stage"])

    summary = {
        "realm": REALM_NAME,
        "checks": results,
        "passed": sum(1 for item in results.values() if item["pass"]),
        "failed": [name for name, item in results.items() if not item["pass"]],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if not summary["failed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
