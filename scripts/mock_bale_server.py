"""Mock Bale server for UI verification of AI Chat reporter registration.

Patches verify_token's default client_factory to return a mock client that simulates Bale's get_me.
Then starts uvicorn with the main app.
"""

from __future__ import annotations

from types import SimpleNamespace


class _MockUser:
    def __init__(self):
        self.id = 987654321
        self.is_bot = True
        self.username = "ai_chat_reporter_bot"
        self.first_name = "AI Chat"
        self.last_name = "Reporter"


class _MockClient:
    def __init__(self, token: str, **kwargs):
        self.token = token

    async def get_me(self):
        return _MockUser()

    async def aclose(self):
        return None


def _mock_factory(token: str):
    return _MockClient(token)


# Patch verify_token's default parameter AFTER importing it
from core.bale import verify_token

verify_token.__defaults__ = (_mock_factory,)

from apps.web.main import app  # noqa: F401

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8002, log_level="error")
