"""Synthetic MCP surface check for the independent customer-relations role."""
import asyncio
from mcp.shared.memory import create_connected_server_and_client_session
from scripts.org_mcp import build_server


class Backend:
    def get(self, path):
        raise AssertionError("network call not allowed in tool inventory smoke")

    def request(self, method, path, **kwargs):
        raise AssertionError("network call not allowed in tool inventory smoke")


async def main():
    server = build_server("CUSTOMER_RELATIONS_MANAGER", Backend(), remote=True,
                         restricted=True, read_only=True)
    async with create_connected_server_and_client_session(server._mcp_server) as session:
        names = {tool.name for tool in (await session.list_tools()).tools}
    required = {"list_ai_chat_conversations", "get_ai_chat_conversation", "get_ai_chat_demand_without_files"}
    forbidden = {"suggest_customer_properties", "record_customer_outcome", "create_staging_visit_request"}
    assert required <= names
    assert not names & forbidden
    print("AI_CHAT_MANAGER_MCP_SMOKE: PASS (independent role surface, three read-only tools, no write tools)")


asyncio.run(main())
