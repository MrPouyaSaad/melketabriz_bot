"""Plan/apply the isolated AI Chat CRM Keycloak realm and operator actions.

Safety rules:
- Secrets are injected from environment variables at runtime and never printed.
- Applying a realm is a dry-run by default; pass --apply explicitly.
- An existing realm is never overwritten; rollback deletes only the dedicated
  ``advisor24-ai-chat-crm`` realm.
- No username or password is hardcoded. Bootstrap users receive a random
  one-time temporary password and must set a personal password and TOTP.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import string
import sys
from pathlib import Path
from urllib.parse import urlsplit

import requests

REALM_NAME = "advisor24-ai-chat-crm"
TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "deploy" / "keycloak" / "advisor24-ai-chat-crm-realm.json"
SECRET_PLACEHOLDERS = {
    "__AI_CHAT_CRM_MANAGER_CLIENT_SECRET__": "AI_CHAT_CRM_MANAGER_CLIENT_SECRET",
    "__AI_CHAT_CRM_ADVISOR_CLIENT_SECRET__": "AI_CHAT_CRM_ADVISOR_CLIENT_SECRET",
    "__AI_CHAT_CRM_SUPERADMIN_CLIENT_SECRET__": "AI_CHAT_CRM_SUPERADMIN_CLIENT_SECRET",
}
ROLE_NAMES = {
    "manager": "AI_CHAT_CRM_MANAGER",
    "advisor": "AI_CHAT_CRM_ADVISOR",
}


class KeycloakAdminError(RuntimeError):
    pass


def load_template(path: Path = TEMPLATE_PATH) -> dict:
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if data.get("realm") != REALM_NAME:
        raise ValueError("unexpected realm template")
    return data


def render_realm(template: dict, env=os.environ) -> dict:
    """Return a copy of the template with client secrets injected from env."""
    text = json.dumps(template, ensure_ascii=False)
    for placeholder, variable in SECRET_PLACEHOLDERS.items():
        value = env.get(variable, "").strip()
        if not value or value == placeholder:
            raise ValueError(f"{variable} must be set in the environment")
        text = text.replace(placeholder, value)
    rendered = json.loads(text)
    if rendered.get("realm") != REALM_NAME:
        raise ValueError("unexpected realm template")
    remaining = [token for token in SECRET_PLACEHOLDERS if token in text]
    if remaining:
        raise ValueError("unresolved secret placeholder")
    return rendered


def realm_plan(template: dict) -> dict:
    """Secret-free summary for review before any production change."""
    return {
        "realm": template["realm"],
        "clients": [
            {
                "clientId": client["clientId"],
                "enabled": client.get("enabled", True),
                "redirectUris": client.get("redirectUris", []),
                "pkce": client.get("attributes", {}).get("pkce.code.challenge.method"),
                "publicClient": client.get("publicClient"),
            }
            for client in template.get("clients", [])
        ],
        "roles": [role["name"] for role in template.get("roles", {}).get("realm", [])],
        "registrationAllowed": template.get("registrationAllowed"),
        "bruteForceProtected": template.get("bruteForceProtected"),
        "otpPolicyType": template.get("otpPolicyType"),
        "revokeRefreshToken": template.get("revokeRefreshToken"),
        "refreshTokenMaxReuse": template.get("refreshTokenMaxReuse"),
        "eventsEnabled": template.get("eventsEnabled"),
        "users": len(template.get("users", [])),
    }


def _base_url(value: str) -> str:
    value = value.rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username or parts.password:
        raise KeycloakAdminError("invalid Keycloak base URL")
    if parts.scheme == "http" and parts.hostname not in {"127.0.0.1", "localhost"}:
        raise KeycloakAdminError("plain HTTP is allowed only for loopback admin access")
    return value


class KeycloakAdmin:
    def __init__(self, base_url: str, username: str, password: str, realm: str = REALM_NAME):
        self.base_url = _base_url(base_url)
        self.realm = realm
        self.session = requests.Session()
        response = self.session.post(
            self.base_url + "/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": username,
                "password": password,
            },
            timeout=20,
        )
        if response.status_code != 200:
            raise KeycloakAdminError("Keycloak admin authentication failed")
        self.session.headers["Authorization"] = "Bearer " + str(response.json().get("access_token", ""))

    def realm_exists(self) -> bool:
        response = self.session.get(f"{self.base_url}/admin/realms/{self.realm}", timeout=20)
        if response.status_code == 200:
            return True
        if response.status_code == 404:
            return False
        raise KeycloakAdminError("cannot inspect realm")

    def create_realm(self, payload: dict) -> None:
        response = self.session.post(f"{self.base_url}/admin/realms", json=payload, timeout=30)
        if response.status_code not in {201, 204}:
            raise KeycloakAdminError("realm creation failed")

    def delete_realm(self) -> None:
        if self.realm != REALM_NAME:
            raise KeycloakAdminError("refusing to delete a non-CRM realm")
        response = self.session.delete(f"{self.base_url}/admin/realms/{self.realm}", timeout=30)
        if response.status_code not in {204, 404}:
            raise KeycloakAdminError("realm deletion failed")

    def _url(self, path: str) -> str:
        return f"{self.base_url}/admin/realms/{self.realm}{path}"

    def find_user(self, username: str) -> dict | None:
        response = self.session.get(self._url("/users"), params={"username": username, "exact": "true"}, timeout=20)
        response.raise_for_status()
        users = response.json()
        return users[0] if users else None

    def create_user(self, username: str, required_actions: list[str]) -> str:
        response = self.session.post(
            self._url("/users"),
            json={
                "username": username,
                "enabled": True,
                "emailVerified": False,
                "requiredActions": required_actions,
            },
            timeout=20,
        )
        if response.status_code not in {201, 204}:
            raise KeycloakAdminError("user creation failed")
        location = response.headers.get("Location", "")
        user_id = location.rstrip("/").split("/")[-1]
        if not user_id:
            user = self.find_user(username)
            if not user:
                raise KeycloakAdminError("created user was not found")
            user_id = user["id"]
        return user_id

    def set_temporary_password(self, user_id: str, username: str, password: str) -> None:
        response = self.session.put(
            self._url(f"/users/{user_id}/reset-password"),
            json={"type": "password", "value": password, "temporary": True},
            timeout=20,
        )
        if response.status_code not in {204, 205}:
            raise KeycloakAdminError("password reset failed")

    def add_required_actions(self, user_id: str, actions: list[str]) -> None:
        user = self.session.get(self._url(f"/users/{user_id}"), timeout=20)
        user.raise_for_status()
        payload = user.json()
        current = list(payload.get("requiredActions") or [])
        for action in actions:
            if action not in current:
                current.append(action)
        response = self.session.put(self._url(f"/users/{user_id}"), json={"requiredActions": current}, timeout=20)
        if response.status_code not in {204, 205}:
            raise KeycloakAdminError("required action update failed")

    def role_representation(self, role_name: str) -> dict:
        response = self.session.get(self._url(f"/roles/{role_name}"), timeout=20)
        response.raise_for_status()
        return response.json()

    def user_realm_roles(self, user_id: str) -> list[str]:
        response = self.session.get(self._url(f"/users/{user_id}/role-mappings/realm"), timeout=20)
        response.raise_for_status()
        return [item.get("name") for item in response.json()]

    def assign_realm_role(self, user_id: str, role_name: str) -> None:
        role = self.role_representation(role_name)
        response = self.session.post(
            self._url(f"/users/{user_id}/role-mappings/realm"),
            json=[{"id": role["id"], "name": role["name"]}],
            timeout=20,
        )
        if response.status_code not in {204, 205}:
            raise KeycloakAdminError("role assignment failed")

    def logout_user(self, user_id: str) -> None:
        self.session.post(self._url(f"/users/{user_id}/logout"), timeout=20)

    def set_enabled(self, user_id: str, enabled: bool) -> None:
        response = self.session.put(self._url(f"/users/{user_id}"), json={"enabled": enabled}, timeout=20)
        if response.status_code not in {204, 205}:
            raise KeycloakAdminError("account status update failed")


def _generate_temporary_password(length: int = 24) -> str:
    alphabet = string.ascii_letters + string.digits + "!@#%+-_"
    while True:
        candidate = "".join(secrets.choice(alphabet) for _ in range(length))
        if (
            any(ch.islower() for ch in candidate)
            and any(ch.isupper() for ch in candidate)
            and any(ch.isdigit() for ch in candidate)
            and any(ch in "!@#%+-_" for ch in candidate)
        ):
            return candidate


def _admin_from_env(args) -> KeycloakAdmin:
    base = args.server or os.environ.get("KEYCLOAK_ADMIN_BASE_URL", "").strip()
    user = os.environ.get("KEYCLOAK_ADMIN_USERNAME", "").strip()
    password = os.environ.get("KEYCLOAK_ADMIN_PASSWORD", "")
    if not base or not user or not password:
        raise KeycloakAdminError(
            "set KEYCLOAK_ADMIN_BASE_URL, KEYCLOAK_ADMIN_USERNAME and KEYCLOAK_ADMIN_PASSWORD"
        )
    return KeycloakAdmin(base, user, password)


def _print_json(data: dict) -> None:
    json.dump(data, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="print secret-free realm plan")
    plan.add_argument("--template", type=Path, default=TEMPLATE_PATH)

    apply_cmd = sub.add_parser("apply-realm", help="create the isolated realm (requires --apply)")
    apply_cmd.add_argument("--server", default="")
    apply_cmd.add_argument("--template", type=Path, default=TEMPLATE_PATH)
    apply_cmd.add_argument("--apply", action="store_true")

    rollback = sub.add_parser("rollback", help="delete only the isolated CRM realm (requires --apply)")
    rollback.add_argument("--server", default="")
    rollback.add_argument("--apply", action="store_true")

    bootstrap = sub.add_parser("bootstrap-user", help="create a manager/advisor with temp password + required actions")
    bootstrap.add_argument("--server", default="")
    bootstrap.add_argument("--username", required=True)
    bootstrap.add_argument("--role", choices=sorted(ROLE_NAMES), required=True)
    bootstrap.add_argument("--apply", action="store_true")

    reset = sub.add_parser("reset-user-password", help="issue a new temporary password and revoke sessions")
    reset.add_argument("--server", default="")
    reset.add_argument("--username", required=True)
    reset.add_argument("--apply", action="store_true")

    disable = sub.add_parser("disable-user", help="disable an advisor/manager account and revoke sessions")
    disable.add_argument("--server", default="")
    disable.add_argument("--username", required=True)
    disable.add_argument("--apply", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            template = load_template(args.template)
            _print_json(realm_plan(template))
            return 0
        if args.command == "apply-realm":
            template = load_template(args.template)
            plan_data = realm_plan(template)
            if not args.apply:
                _print_json({"dry_run": True, "action": "create_realm", "plan": plan_data})
                return 0
            payload = render_realm(template)
            admin = _admin_from_env(args)
            if admin.realm_exists():
                raise KeycloakAdminError("realm already exists; refusing to overwrite")
            admin.create_realm(payload)
            _print_json({"applied": True, "realm": REALM_NAME, "clients": len(payload.get("clients", []))})
            return 0
        if args.command == "rollback":
            if not args.apply:
                _print_json({"dry_run": True, "action": "delete_realm", "realm": REALM_NAME})
                return 0
            admin = _admin_from_env(args)
            admin.delete_realm()
            _print_json({"rolled_back": True, "realm": REALM_NAME})
            return 0
        if args.command in {"bootstrap-user", "reset-user-password", "disable-user"}:
            if not args.apply:
                _print_json(
                    {
                        "dry_run": True,
                        "action": args.command,
                        "username": args.username,
                        "role": getattr(args, "role", None),
                    }
                )
                return 0
            admin = _admin_from_env(args)
            username = args.username.strip()
            if not username:
                raise KeycloakAdminError("username is required")
            if args.command == "bootstrap-user":
                if admin.find_user(username):
                    raise KeycloakAdminError("user already exists")
                role_name = ROLE_NAMES[args.role]
                if role_name not in {"AI_CHAT_CRM_MANAGER", "AI_CHAT_CRM_ADVISOR"}:
                    raise KeycloakAdminError("role is not allowed")
                user_id = admin.create_user(username, ["UPDATE_PASSWORD", "CONFIGURE_TOTP"])
                temp = _generate_temporary_password()
                admin.set_temporary_password(user_id, username, temp)
                admin.assign_realm_role(user_id, role_name)
                _print_json(
                    {
                        "created": True,
                        "username": username,
                        "role": role_name,
                        "temporary_password": temp,
                        "warning": "Show once to the owner privately. The user must set a personal password and configure TOTP. Never store this value in logs.",
                    }
                )
                return 0
            user = admin.find_user(username)
            if not user:
                raise KeycloakAdminError("user not found")
            user_id = user["id"]
            if args.command == "reset-user-password":
                temp = _generate_temporary_password()
                admin.set_temporary_password(user_id, username, temp)
                admin.add_required_actions(user_id, ["UPDATE_PASSWORD", "CONFIGURE_TOTP"])
                admin.logout_user(user_id)
                _print_json(
                    {
                        "reset": True,
                        "username": username,
                        "temporary_password": temp,
                        "warning": "Show once to the owner privately. Never store this value in logs.",
                    }
                )
                return 0
            if args.command == "disable-user":
                roles = admin.user_realm_roles(user_id)
                if not any(role in {"AI_CHAT_CRM_MANAGER", "AI_CHAT_CRM_ADVISOR"} for role in roles):
                    raise KeycloakAdminError("user is not an AI Chat CRM account")
                admin.set_enabled(user_id, False)
                admin.logout_user(user_id)
                _print_json({"disabled": True, "username": username})
                return 0
    except (KeycloakAdminError, ValueError, requests.RequestException) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
