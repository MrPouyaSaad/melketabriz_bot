"""Synthetic contract checks for the Bale WebView initData validator.

These fixtures never use production credentials or production initData.  They
cover fields that may appear in a real WebView while keeping authentication
strict: the fixture is accepted only when its documented HMAC is exact.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import unittest
from urllib.parse import urlencode

from baleRobot import InvalidInitData, parse_init_data, validate_init_data


TOKEN = "synthetic-bale-token-never-production"


def signed_init_data(*, uppercase_hash: bool = False) -> str:
    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AA-synthetic-webview-query",
        "user": json.dumps({
            "id": 101,
            "first_name": "پویان",
            "username": "synthetic_user",
            "allows_write_to_pm": True,
            "photo_url": "https://example.invalid/avatar.svg",
        }, ensure_ascii=False, separators=(",", ":")),
        # These extra signed fields are accepted as opaque key/value pairs.
        # They are intentionally not trusted by the application after HMAC.
        "chat_type": "private",
        "chat_instance": "synthetic-chat-instance",
        "receiver": "synthetic-receiver",
        "can_send_after": "0",
        "start_param": "پژوهش-آزمایشی",
    }
    data_check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret_key = hmac.new(TOKEN.encode("utf-8"), b"WebAppData", hashlib.sha256).digest()
    digest = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    fields["hash"] = digest.upper() if uppercase_hash else digest
    return urlencode(fields, encoding="utf-8")


class BaleInitDataContractTests(unittest.TestCase):
    def test_realistic_extra_fields_and_unicode_are_valid(self):
        raw = signed_init_data()
        parsed = validate_init_data(raw, TOKEN)
        fields = parse_init_data(raw)
        self.assertEqual(parsed.user.id, 101)
        self.assertEqual(parsed.user.first_name, "پویان")
        self.assertEqual(set(fields) - {"hash"}, {
            "auth_date", "query_id", "user", "chat_type", "chat_instance",
            "receiver", "can_send_after", "start_param",
        })

    def test_parameter_order_does_not_change_validation(self):
        raw = signed_init_data()
        self.assertIsNotNone(validate_init_data("&".join(reversed(raw.split("&"))), TOKEN))

    def test_hash_is_required_to_be_the_exact_lowercase_hex_value(self):
        with self.assertRaises(InvalidInitData):
            validate_init_data(signed_init_data(uppercase_hash=True), TOKEN)

    def test_duplicate_parameter_is_not_an_alternate_valid_signature_format(self):
        raw = signed_init_data()
        fields = parse_init_data(raw)
        duplicate = raw.replace(
            "chat_type=private",
            "chat_type=private&chat_type=group",
            1,
        )
        with self.assertRaises(InvalidInitData):
            validate_init_data(duplicate, TOKEN)
        self.assertEqual(fields["chat_type"], "private")


if __name__ == "__main__":
    unittest.main()
