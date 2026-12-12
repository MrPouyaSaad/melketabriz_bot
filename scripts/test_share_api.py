"""Regression: share-by-code fetch must send the property-API header set.

Live upstream answered the old UA-only request with HTTP 400
(«کارشناس مورد نظر معتبر نمی‌باشد») while the list API with the full
header set worked from the same process. The shared adapter now mirrors
``bot.api_client.HEADERS`` and retries only transient failures.
"""
import unittest
from unittest.mock import patch

import requests

from bot import share_api


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {
            "status": "success", "data": {"code": "46914", "template": "توضیحات کامل ملک"}}
        self.text = text or str(self._payload)

    def json(self):
        return self._payload


class ShareApiHeaderTests(unittest.TestCase):
    def setUp(self):
        self.logs = []
        self.log_patch = patch.object(share_api, "_log", self.logs.append)
        self.log_patch.start()
        self.addCleanup(self.log_patch.stop)

    def fetch(self, code="46914", **kwargs):
        kwargs.setdefault("use_cache", False)
        kwargs.setdefault("cache_result", False)
        return share_api.fetch_share_template_result(code, **kwargs)

    def test_request_uses_property_api_header_set_and_code_url(self):
        with patch.object(share_api.requests, "get", return_value=FakeResponse()) as get:
            result = self.fetch()
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["template"], "توضیحات کامل ملک")
        args, kwargs = get.call_args
        self.assertTrue(args[0].endswith("/by-code/46914"), args[0])
        headers = kwargs.get("headers") or {}
        self.assertEqual(headers.get("Accept"), "application/json, text/plain, */*")
        self.assertIn("melketabriz.com", headers.get("Referer", ""))
        self.assertTrue(headers.get("Accept-Language", "").startswith("fa-IR"))
        self.assertEqual(kwargs.get("proxies"), {"http": None, "https": None})

    def test_http_400_is_not_retried_and_logs_upstream_body(self):
        body = '{"statusCode":400,"message":"کارشناس مورد نظر معتبر نمی‌باشد"}'
        with patch.object(share_api.requests, "get",
                          return_value=FakeResponse(400, text=body)) as get:
            result = self.fetch()
        self.assertEqual(result["status"], "fetch_error")
        self.assertEqual(get.call_count, 1)
        self.assertTrue(any("HTTP 400" in line and "کارشناس" in line for line in self.logs), self.logs)

    def test_http_500_is_retried_once_then_succeeds(self):
        with patch.object(share_api.requests, "get",
                          side_effect=[FakeResponse(500, text="boom"), FakeResponse()]) as get:
            result = self.fetch()
        self.assertEqual(result["status"], "available")
        self.assertEqual(get.call_count, 2)

    def test_network_error_is_retried_once_then_fetch_error(self):
        with patch.object(share_api.requests, "get",
                          side_effect=requests.ReadTimeout("slow")) as get:
            result = self.fetch()
        self.assertEqual(result["status"], "fetch_error")
        self.assertEqual(get.call_count, 2)
        self.assertTrue(any("request failed" in line for line in self.logs), self.logs)

    def test_404_is_no_description_without_retry(self):
        with patch.object(share_api.requests, "get", return_value=FakeResponse(404, text="")) as get:
            result = self.fetch()
        self.assertEqual(result["status"], "no_description")
        self.assertEqual(get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
