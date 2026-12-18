"""Keycloak Admin API client for advisor accounts (Phase 05).

Credentials come only from env. Fails closed: any missing env or HTTP error
raises, so the panel never pretends an account exists when it does not.
"""
from __future__ import annotations

import os
from typing import Mapping

import requests

REALM = "advisor24-ai-chat-crm"
ADVISOR_ROLE = "AI_CHAT_CRM_ADVISOR"
MANAGER_ROLE = "AI_CHAT_CRM_MANAGER"
SUPER_ADMIN_ROLE = "AI_CHAT_CRM_SUPER_ADMIN"
CRM_ROLES = (SUPER_ADMIN_ROLE, MANAGER_ROLE, ADVISOR_ROLE)


class KeycloakAdminUnavailable(RuntimeError):
    pass


class KeycloakAdminClient:
    def __init__(self, env: Mapping[str, str] | None = None, *, session: requests.Session | None = None,
                 timeout: float = 20.0):
        self.env = os.environ if env is None else env
        self.timeout = timeout
        self._session = session
        self._token: str | None = None

    def _base(self) -> str:
        base = (self.env.get("AI_CHAT_CRM_KEYCLOAK_ADMIN_BASE_URL") or "").strip().rstrip("/")
        if not base:
            raise KeycloakAdminUnavailable("Keycloak admin URL is not set")
        return base

    def _session_obj(self) -> requests.Session:
        if self._session is not None:
            return self._session
        if self._token is None:
            user = (self.env.get("AI_CHAT_CRM_KEYCLOAK_ADMIN_USERNAME") or "").strip()
            password = self.env.get("AI_CHAT_CRM_KEYCLOAK_ADMIN_PASSWORD") or ""
            if not user or not password:
                raise KeycloakAdminUnavailable("Keycloak admin credentials are not set")
            s = requests.Session()
            r = s.post(self._base() + "/realms/master/protocol/openid-connect/token",
                       data={"grant_type": "password", "client_id": "admin-cli",
                             "username": user, "password": password}, timeout=self.timeout)
            if r.status_code != 200:
                raise KeycloakAdminUnavailable("Keycloak admin login failed")
            self._token = str(r.json().get("access_token") or "")
            s.headers["Authorization"] = "Bearer " + self._token
            self._session = s
        return self._session

    def _url(self, path: str) -> str:
        return f"{self._base()}/admin/realms/{REALM}{path}"

    def _call(self, method: str, path: str, **kw):
        r = self._session_obj().request(method, self._url(path), timeout=self.timeout, **kw)
        if r.status_code not in (200, 201, 204, 205):
            raise KeycloakAdminUnavailable(f"Keycloak request failed ({r.status_code})")
        return r

    def find_user(self, username: str) -> dict | None:
        r = self._call("GET", "/users", params={"username": username, "exact": "true"})
        users = r.json() if r.content else []
        return users[0] if users else None

    # ---- Phase 10: accounts for the super-admin panel ----
    def list_users(self, query: str = "", *, max_records: int = 200) -> list[dict]:
        params: dict = {"max": max_records}
        if query:
            params["search"] = query
        r = self._call("GET", "/users", params=params)
        users = r.json() if r.content else []
        out = []
        for u in users or []:
            out.append({
                "id": str(u.get("id") or ""),
                "username": str(u.get("username") or ""),
                "first_name": str(u.get("firstName") or ""),
                "last_name": str(u.get("lastName") or ""),
                "enabled": bool(u.get("enabled")),
                "email_verified": bool(u.get("emailVerified")),
                "required_actions": [str(a) for a in (u.get("requiredActions") or [])],
                "created_at": int(u.get("createdTimestamp") or 0) // 1000,
            })
        return out

    def user_roles(self, user_id: str) -> list[str]:
        r = self._call("GET", f"/users/{user_id}/role-mappings/realm")
        items = r.json() if r.content else []
        return [str(i.get("name")) for i in (items or []) if i.get("name") in CRM_ROLES]

    def list_users_with_roles(self, query: str = "") -> list[dict]:
        users = self.list_users(query)
        for u in users:
            try:
                u["roles"] = self.user_roles(u["id"])
            except KeycloakAdminUnavailable:
                u["roles"] = []
        return users

    def _create_user(self, username: str, role_name: str, first_name: str, last_name: str,
                     required_actions: list[str]) -> str:
        existing = self.find_user(username)
        if existing:
            return str(existing["id"])
        r = self._call("POST", "/users", json={
            "username": username, "enabled": True, "emailVerified": False,
            "firstName": first_name, "lastName": last_name,
            "requiredActions": required_actions,
        })
        loc = r.headers.get("Location", "")
        uid = loc.rstrip("/").split("/")[-1] if loc else ""
        if not uid:
            u = self.find_user(username)
            if not u:
                raise KeycloakAdminUnavailable("created user was not found")
            uid = str(u["id"])
        role = self._call("GET", f"/roles/{role_name}").json()
        self._call("POST", f"/users/{uid}/role-mappings/realm",
                   json=[{"id": role["id"], "name": role["name"]}])
        return uid

    def create_manager(self, username: str, first_name: str = "", last_name: str = "") -> str:
        return self._create_user(username, MANAGER_ROLE, first_name, last_name,
                                 ["UPDATE_PASSWORD", "CONFIGURE_TOTP"])

    def create_superadmin(self, username: str, first_name: str = "", last_name: str = "") -> str:
        # MFA is forced: Keycloak requires TOTP setup on first login, and the
        # panel rejects super-admin tokens without MFA proof (auth layer).
        return self._create_user(username, SUPER_ADMIN_ROLE, first_name, last_name,
                                 ["UPDATE_PASSWORD", "CONFIGURE_TOTP"])

    def set_realm_roles(self, user_id: str, roles: list[str]) -> None:
        current = set(self.user_roles(user_id))
        wanted = set(r for r in roles if r in CRM_ROLES)
        for role_name in wanted - current:
            role = self._call("GET", f"/roles/{role_name}").json()
            self._call("POST", f"/users/{user_id}/role-mappings/realm",
                       json=[{"id": role["id"], "name": role["name"]}])
        for role_name in current - wanted:
            role = self._call("GET", f"/roles/{role_name}").json()
            self._call("DELETE", f"/users/{user_id}/role-mappings/realm",
                       json=[{"id": role["id"], "name": role["name"]}])

    def create_advisor(self, username: str, first_name: str, last_name: str) -> str:
        existing = self.find_user(username)
        if existing:
            return str(existing["id"])
        r = self._call("POST", "/users", json={
            "username": username, "enabled": True, "emailVerified": False,
            "firstName": first_name, "lastName": last_name,
            "requiredActions": ["UPDATE_PASSWORD", "CONFIGURE_TOTP"],
        })
        loc = r.headers.get("Location", "")
        uid = loc.rstrip("/").split("/")[-1] if loc else ""
        if not uid:
            u = self.find_user(username)
            if not u:
                raise KeycloakAdminUnavailable("created user was not found")
            uid = str(u["id"])
        role = self._call("GET", f"/roles/{ADVISOR_ROLE}").json()
        self._call("POST", f"/users/{uid}/role-mappings/realm",
                   json=[{"id": role["id"], "name": role["name"]}])
        return uid

    def set_enabled(self, user_id: str, enabled: bool) -> None:
        self._call("PUT", f"/users/{user_id}", json={"enabled": enabled})

    def logout_user(self, user_id: str) -> None:
        try:
            self._session_obj().post(self._url(f"/users/{user_id}/logout"), timeout=self.timeout)
        except requests.RequestException:
            pass

    def set_password(self, user_id: str, password: str, *, temporary: bool) -> None:
        self._call("PUT", f"/users/{user_id}/reset-password",
                   json={"type": "password", "value": password, "temporary": temporary})

    def clear_required_action(self, user_id: str, action: str) -> None:
        u = self._call("GET", f"/users/{user_id}").json()
        actions = [a for a in (u.get("requiredActions") or []) if a != action]
        self._call("PUT", f"/users/{user_id}", json={"requiredActions": actions})

    def reset_password_required(self, user_id: str) -> None:
        """Force password change + TOTP on next login; revokes Keycloak sessions."""
        u = self._call("GET", f"/users/{user_id}").json()
        actions = list(u.get("requiredActions") or [])
        for a in ("UPDATE_PASSWORD", "CONFIGURE_TOTP"):
            if a not in actions:
                actions.append(a)
        self._call("PUT", f"/users/{user_id}", json={"requiredActions": actions})
        self.logout_user(user_id)
