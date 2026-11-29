from mcp.server.auth.provider import TokenVerifier, AccessToken
import inspect
print("AccessToken fields:", AccessToken.__dataclass_fields__ if hasattr(AccessToken,'__dataclass_fields__') else AccessToken.__init__.__code__.co_varnames)
print("verify_token:", inspect.signature(TokenVerifier.verify_token))
