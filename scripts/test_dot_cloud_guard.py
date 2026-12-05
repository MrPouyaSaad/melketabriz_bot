import os
import unittest
from unittest.mock import patch

from starlette.requests import Request

from apps.web.dot_console import CLOUD_HOST, enabled


class DotCloudGuardTests(unittest.TestCase):
    def test_only_opted_in_https_host_from_local_proxy(self):
        config = {
            "ADVISOR24_DOT_CONSOLE_ENABLED": "1",
            "ADVISOR24_DOT_CLOUD_ENABLED": "1",
            "BOT_ENVIRONMENT": "staging",
            "WEB_HOST": "127.0.0.1",
            "DATABASE_URL": "postgresql+psycopg://advisor24_staging@127.0.0.1:55432/advisor24_staging",
        }

        def request(host=CLOUD_HOST, scheme="https", peer="127.0.0.1"):
            return Request({"type": "http", "path": "/dot-console", "scheme": scheme,
                            "headers": [(b"host", host.encode())], "client": (peer, 1)})

        with patch.dict(os.environ, config, clear=True):
            self.assertTrue(enabled(request()))
            self.assertTrue(enabled(request(host="localhost", scheme="http")))
            self.assertFalse(enabled(request(scheme="http")))
            self.assertFalse(enabled(request(peer="192.0.2.1")))
            self.assertFalse(enabled(request(host="advisor24.ir")))
            for name, value in (("ADVISOR24_DOT_CLOUD_ENABLED", "0"),
                                ("BOT_ENVIRONMENT", "production"),
                                ("DATABASE_URL", "postgresql://different/database")):
                with self.subTest(setting=name), patch.dict(os.environ, {name: value}):
                    self.assertFalse(enabled(request()))
