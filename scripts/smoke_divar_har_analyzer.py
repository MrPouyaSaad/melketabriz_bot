"""Offline tests for scripts/analyze_divar_har.py.

Verifies the analyzer distinguishes verified browser traffic formats:
  * mapview viewport (clusters/count) is NOT listing cards,
  * actionlog is telemetry (no cursor),
  * a normal document with a reCAPTCHA include is NOT a challenge,
  * a real challenge document IS flagged,
  * listing-card data is detected only when present.
No network access.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT))
sys.path.append(str(ROOT / "scripts"))

import analyze_divar_har as A  # noqa: E402


def _entry(method, url, status, mime, text):
    return {
        "request": {"method": method, "url": url},
        "response": {"status": status, "content": {"mimeType": mime, "text": text}},
    }


MAPVIEW = '{"clusters": [[1,2,3]], "count": 30943, "count_text": "۳۰٬۹۴۳", "map_idle_action_log": []}'
ACTIONLOG = "{}"
CARDS_DOC = ("<html><head><script src='https://www.google.com/recaptcha/api.js'></script>"
             "</head><body>"
             "<a class='kt-post-card__action' href='/v/x/gakvkyPJ'><div class='kt-post-card__title'>t</div></a>"
             "<a class='kt-post-card__action' href='/v/x/abc12345'><div class='kt-post-card__title'>u</div></a>"
             "</body></html>")
CHALLENGE_DOC = "<html><body><div id='cf-challenge'>just a moment</div></body></html>"


def _har():
    return {"log": {"entries": [
        _entry("POST", "https://api.divar.ir/v8/mapview/viewport", 200, "application/json", MAPVIEW),
        _entry("POST", "https://api.divar.ir/v8/actionlog/send", 200, "application/json", ACTIONLOG),
        _entry("GET", "https://divar.ir/s/tabriz/buy-apartment", 200, "text/html", CARDS_DOC),
        _entry("GET", "https://divar.ir/s/tabriz/buy-apartment?blocked", 200, "text/html", CHALLENGE_DOC),
        _entry("GET", "https://api.divar.ir/v8/denied", 403, "application/json", "{}"),
    ]}}


class HarAnalyzer(unittest.TestCase):
    def test_classification_counts(self):
        r = A.summarize(_har())
        self.assertEqual(r["entries"], 5)
        self.assertEqual(r["kinds"].get("mapview"), 1)
        self.assertEqual(r["kinds"].get("telemetry"), 1)
        self.assertEqual(r["kinds"].get("document"), 2)
        self.assertEqual(r["status"].get(403), 1)

    def test_mapview_is_not_cards(self):
        r = A.summarize(_har())
        self.assertEqual(r["mapview"]["count"], 30943)
        self.assertTrue(r["mapview"]["has_clusters"])
        self.assertFalse(r["mapview"]["contains_cards"])
        self.assertIn("note", r)

    def test_actionlog_is_telemetry_not_cursor(self):
        r = A.summarize(_har())
        self.assertEqual(r["telemetry_entries"], 1)
        self.assertNotIn("cursor", r)
        self.assertNotIn("next_page", r)

    def test_recaptcha_document_not_challenge_but_has_cards(self):
        r = A.summarize(_har())
        self.assertTrue(r["listing_data_present"])
        self.assertTrue(any(d["cards"] == 2 for d in r["documents_with_cards"]))
        markers = [h["marker"] for h in r["challenge_hits"]]
        self.assertNotIn("captcha", markers)  # recaptcha include is not a hit

    def test_real_challenge_flagged(self):
        r = A.summarize(_har())
        self.assertTrue(any(h["marker"] == "cf-challenge" for h in r["challenge_hits"]))

    def test_classify_helper(self):
        e = _entry("POST", "https://api.divar.ir/v8/mapview/viewport", 200, "application/json", MAPVIEW)
        self.assertEqual(A.classify(e), "mapview")


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)