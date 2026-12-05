"""Generate a secret-free import template for the dedicated sandbox realm."""
import argparse
import json
from pathlib import Path
from scripts.org_mcp_oauth import ROLE_SCOPES


def realm():
    scopes, clients = [], []
    for role, scope in ROLE_SCOPES.items():
        suffix = role.lower().replace("_", "-")
        audience = f"${{ADVISOR24_OAUTH_RESOURCE_{role}}}"
        scopes.append({"name": scope, "protocol": "openid-connect",
                       "attributes": {"include.in.token.scope": "true"},
                       "protocolMappers": [{
                           "name": "exact MCP resource audience", "protocol": "openid-connect",
                           "protocolMapper": "oidc-audience-mapper", "config": {
                               "included.client.audience": audience,
                               "access.token.claim": "true", "introspection.token.claim": "true",
                               "id.token.claim": "false",
                           },
                       }]})
        clients.extend([
            {"clientId": f"advisor24-{suffix}", "enabled": True, "protocol": "openid-connect",
             "publicClient": True, "standardFlowEnabled": True, "directAccessGrantsEnabled": False,
             "implicitFlowEnabled": False, "serviceAccountsEnabled": False, "fullScopeAllowed": False,
             "redirectUris": [f"${{ADVISOR24_OAUTH_REDIRECT_{role}}}"],
             "attributes": {"pkce.code.challenge.method": "S256"},
             "defaultClientScopes": [], "optionalClientScopes": [scope]},
            {"clientId": audience, "enabled": True, "protocol": "openid-connect",
             "publicClient": False, "standardFlowEnabled": False, "directAccessGrantsEnabled": False,
             "implicitFlowEnabled": False, "serviceAccountsEnabled": False, "fullScopeAllowed": False,
             "clientAuthenticatorType": "client-secret",
             "secret": f"${{ADVISOR24_INTROSPECTION_CLIENT_SECRET_{role}}}",
             "defaultClientScopes": [], "optionalClientScopes": []},
        ])
    return {"realm": "advisor24-org-sandbox", "enabled": True, "sslRequired": "all",
            "registrationAllowed": False, "bruteForceProtected": True,
            "accessTokenLifespan": 300, "revokeRefreshToken": True, "refreshTokenMaxReuse": 0,
            "defaultDefaultClientScopes": [], "defaultOptionalClientScopes": [],
            "roles": {"realm": [{"name": role} for role in ROLE_SCOPES]},
            "scopeMappings": [{"clientScope": scope, "roles": [role]} for role, scope in ROLE_SCOPES.items()],
            "clientScopes": scopes, "clients": clients, "users": []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    # Always write placeholders, not values from the current environment.
    with options.output.open("x", encoding="utf-8") as file:
        json.dump(realm(), file, indent=2)
        file.write("\n")


if __name__ == "__main__":
    main()
