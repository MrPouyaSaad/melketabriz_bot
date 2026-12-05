"""OAuth resource-server validation using the existing IdP's RFC 7662 endpoint."""
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx


ROLE_SCOPES = {"CEO": "advisor24.org.ceo", "FILING_MANAGER": "advisor24.org.filing",
               "MARKETING_MANAGER": "advisor24.org.marketing",
               "CUSTOMER_RELATIONS_MANAGER": "advisor24.org.customer-relations"}


def https_url(value):
    parts = urlsplit(value)
    if (not value.isascii() or any(ch.isspace() or ch in '"\\<>' for ch in value)
            or parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment):
        raise ValueError("OAuth endpoints must be configured as HTTPS URLs")
    return value


@dataclass(frozen=True)
class OAuthResource:
    role: str
    issuer: str
    resource: str
    introspection: str
    max_lifetime: int = 300
    subject: str | None = None

    def __post_init__(self):
        for value in (self.issuer, self.resource, self.introspection):
            https_url(value)
        if (self.role not in ROLE_SCOPES or urlsplit(self.resource).path not in {"/mcp", "/customer/mcp"}
                or not 1 <= self.max_lifetime <= 900
                or (self.subject is not None and not self.subject.strip())):
            raise ValueError("Invalid OAuth resource configuration")

    @property
    def scope(self):
        return ROLE_SCOPES[self.role]

    @property
    def metadata_url(self):
        resource = urlsplit(self.resource)
        return resource._replace(path="/.well-known/oauth-protected-resource" + resource.path).geturl()

    def metadata(self):
        return {"resource": self.resource, "authorization_servers": [self.issuer],
                "scopes_supported": [self.scope], "bearer_methods_supported": ["header"]}

    async def check(self, token, client):
        # No positive cache: revocation is checked on every MCP request.
        if len(token) > 8192 or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
            return "invalid_token"
        try:
            response = await client.post(self.introspection, data={
                "token": token, "token_type_hint": "access_token",
            })
            response.raise_for_status()
            claims = response.json()
        except (httpx.HTTPError, ValueError):
            return "identity_unavailable"
        if not isinstance(claims, dict):
            return "invalid_token"
        now = time.time()
        aud, exp, iat, nbf = (claims.get(key) for key in ("aud", "exp", "iat", "nbf"))
        if (claims.get("active") is not True or claims.get("iss") != self.issuer
                or aud not in (self.resource, [self.resource])
                or type(exp) is not int or type(iat) is not int
                or not iat <= now < exp or not 0 < exp - iat <= self.max_lifetime
                or (nbf is not None and (type(nbf) is not int or nbf > now))
                or not isinstance(claims.get("sub"), str) or not claims["sub"].strip()
                or (self.subject is not None and claims["sub"] != self.subject)
                or str(claims.get("token_type", "")).lower() != "bearer"):
            return "invalid_token"
        scope = claims.get("scope")
        roles = set(scope.split()) & set(ROLE_SCOPES.values()) if isinstance(scope, str) else set()
        return "ok" if roles == {self.scope} else "insufficient_scope"
