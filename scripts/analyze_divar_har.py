"""Analyze a Divar browser HAR capture (offline, read-only).

Classifies each entry and reports, without dumping sensitive bodies:
  * request/response counts by status and MIME type,
  * the mapview viewport response (clusters/count; NOT listing cards),
  * the actionlog telemetry response (NOT a pagination cursor),
  * any HTML document that actually contains listing cards,
  * any entry whose body trips the challenge detector (with the matched marker).

It never treats mapview clusters as listing cards and never treats actionlog
tokens as cursors. Set DIVAR_HAR_LOG to also emit a per-entry line.

Usage: python scripts/analyze_divar_har.py <file.har>
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

sys.path.append(str(Path(__file__).resolve().parents[1]))
from divar_collector import policy, result_parser  # noqa: E402


def _body(entry: dict) -> str:
    content = entry.get("response", {}).get("content", {}) or {}
    text = content.get("text") or ""
    if not text and content.get("_bytes"):
        try:
            text = content["_bytes"].decode("utf-8", "replace")
        except Exception:
            text = ""
    return text


def _url(entry: dict) -> str:
    return entry.get("request", {}).get("url", "")


def classify(entry: dict) -> str:
    url = _url(entry)
    mime = (entry.get("response", {}).get("content", {}) or {}).get("mimeType", "")
    if "mapview/viewport" in url:
        return "mapview"
    if "actionlog/send" in url:
        return "telemetry"
    if "html" in mime:
        return "document"
    if "json" in mime:
        return "json"
    if "protobuf" in mime:
        return "protobuf"
    return "other"


def _json_body(entry: dict):
    try:
        return json.loads(_body(entry))
    except Exception:
        return None


def summarize(har: dict) -> dict:
    entries = har.get("log", {}).get("entries", [])
    status = Counter()
    mime = Counter()
    kinds = Counter()
    mapview = None
    telemetry = 0
    documents_with_cards = []
    challenge_hits = []
    listing_data_present = False

    for entry in entries:
        status[entry.get("response", {}).get("status")] += 1
        mime[(entry.get("response", {}).get("content", {}) or {}).get("mimeType", "?")] += 1
        kind = classify(entry)
        kinds[kind] += 1
        body = _body(entry)
        marker = policy.challenge_marker(body)
        if marker:
            challenge_hits.append({"url": _url(entry).split("?")[0], "marker": marker,
                                   "status": entry.get("response", {}).get("status")})
        if kind == "mapview":
            payload = _json_body(entry) or {}
            mapview = {
                "url": _url(entry).split("?")[0],
                "count": payload.get("count"),
                "has_clusters": "clusters" in payload,
                "keys": sorted(payload.keys()) if isinstance(payload, dict) else [],
                "contains_cards": "kt-post-card" in body,
            }
        elif kind == "telemetry":
            telemetry += 1
        elif kind == "document":
            cards, _ = result_parser.parse_cards(body) if body else ([], [])
            if cards:
                listing_data_present = True
                documents_with_cards.append({"url": _url(entry).split("?")[0], "cards": len(cards)})
            if "kt-post-card" in body:
                listing_data_present = True

    return {
        "entries": len(entries),
        "status": dict(status),
        "mime": dict(mime),
        "kinds": dict(kinds),
        "mapview": mapview,
        "telemetry_entries": telemetry,
        "documents_with_cards": documents_with_cards,
        "listing_data_present": listing_data_present,
        "challenge_hits": challenge_hits,
        "note": ("mapview clusters/count are not listing cards; actionlog tokens are "
                 "telemetry, not pagination cursors"),
    }


def main(argv=None) -> int:
    argv = argv or sys.argv[1:]
    if not argv:
        print("usage: python scripts/analyze_divar_har.py <file.har>")
        return 2
    har = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    report = summarize(har)
    if os.getenv("DIVAR_HAR_LOG"):
        for entry in har.get("log", {}).get("entries", []):
            print(classify(entry), entry.get("response", {}).get("status"),
                  _url(entry).split("?")[0])
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())