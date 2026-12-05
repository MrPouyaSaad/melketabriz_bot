"""Read-only client for an already authorized Metricool MCP connection."""
import json
import os
from datetime import datetime, time, timedelta
from urllib.parse import urlsplit

from core.org_marketing import MarketingSnapshot
from core.org_schedule import TEHRAN


METRIC_FIELDS = [
    "IGPO28", "IGPO14", "IGPO12", "IGPO15", "IGPO27",
    "IGRE23", "IGRE11", "IGRE09", "IGRE12", "IGRE21", "IGST10",
]
READ_TOOL = "getAnalyticsDataByMetrics"


class MetricoolReader:
    def __init__(self, endpoint, brand, token):
        url = urlsplit(endpoint)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment or not brand or not token):
            raise ValueError("Approved HTTPS Metricool connection, brand and token required")
        self.endpoint, self.brand, self._token = endpoint, brand, token

    @classmethod
    def configured(cls):
        endpoint = os.getenv("ADVISOR24_METRICOOL_MCP_URL")
        if not endpoint:
            return None
        return cls(endpoint, os.getenv("ADVISOR24_METRICOOL_BRAND_ID", ""),
                   os.getenv("ADVISOR24_METRICOOL_MCP_TOKEN", ""))

    async def fetch(self, day):
        import httpx
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        start, end = day - timedelta(days=7), day - timedelta(days=1)
        async with httpx.AsyncClient(headers={"Authorization": "Bearer " + self._token},
                                     follow_redirects=False, trust_env=False, timeout=20) as http:
            async with streamable_http_client(self.endpoint, http_client=http) as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    result = await session.call_tool(READ_TOOL, {
                        "brandId": self.brand,
                        "from": datetime.combine(start, time.min, TEHRAN).isoformat(timespec="seconds"),
                        "to": datetime.combine(end, time(23, 59, 59), TEHRAN).isoformat(timespec="seconds"),
                        "metrics": METRIC_FIELDS,
                    })
        if result.isError:
            raise ValueError("Metricool read failed")
        payload = result.structuredContent
        if payload is None and len(result.content) == 1 and result.content[0].type == "text":
            payload = json.loads(result.content[0].text)
        return self.snapshot(payload, start, end)

    def snapshot(self, payload, start, end):
        """An authorized normalized export is required; unknown formats fail closed."""
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise ValueError("Unrecognized Metricool response; normalized labeled items are required")
        return MarketingSnapshot.model_validate({
            "source": "metricool", "source_reference": f"Metricool authorized brand {self.brand}",
            "start": start, "end": end, "items": payload["items"],
        })
