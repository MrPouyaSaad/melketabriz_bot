"""Offline source-page contract test for saved filter links.

The source and image adapters are mocked.  This verifies that a link cache
stores bounded pages, keeps source order, exposes ``has_more`` and does not
silently collapse 25+ results into the first 24.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot import api_client, images
from core import search_link_cache as cache


def raw(code: int) -> dict:
    return {"code": str(code), "title": f"property-{code}", "totalPrice": code,
            "isRental": False, "isPublished": True, "images": [],
            "inputs": {"rooms": "2"}}


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="advisor24-link-pages-") as folder:
        cache.BASE_DIR = Path(folder)
        source = {"source_id": "pagination-test", "source_version": "1",
                  "link_search_ttl_seconds": 3600, "empty_ttl_seconds": 10}
        filters = {"mode": "filters", "trade": "buy"}
        cases = (0, 1, 24, 25, 48, 49, 100, 101, 150)
        with patch.object(cache, "_source", return_value=source), \
             patch.object(api_client, "fetch_images_by_code", return_value=([], "empty")), \
             patch.object(images, "download_property_images_sync", return_value=([], "")):
            for total in cases:
                rows = [raw(index) for index in range(total)]

                def fetch(_filters, page=1, limit=24, source=None):
                    start = (page - 1) * limit
                    return {"status": True, "list": rows[start:start + limit]}

                short_id = f"case-{total}"
                all_rows = []
                page = 1
                with patch.object(api_client, "fetch_properties", side_effect=fetch):
                    while True:
                        status = cache.prepare_link_cache("tenant-test", short_id, filters,
                                                          "test", page=page)
                        assert status["status"] in {"ready", "ready_empty"}, status
                        current_status, current_rows, meta = cache.prepared_results(
                            "tenant-test", short_id, filters, "test", page=page)
                        assert current_status in {"ready", "ready_empty"}
                        all_rows.extend(current_rows)
                        if not meta["has_more"]:
                            break
                        page += 1
                        assert page <= 20
                assert [item["code"] for item in all_rows] == [str(i) for i in range(total)]
                assert len(all_rows) == total

            # A source that ignores ``limit`` must not make a single snapshot
            # page unbounded.  The next page remains an explicit request.
            def oversized(_filters, page=1, limit=24, source=None):
                return {"status": True, "list": [raw(index) for index in range(100)]}

            with patch.object(api_client, "fetch_properties", side_effect=oversized):
                status = cache.prepare_link_cache("tenant-test", "oversized", filters,
                                                  "test", page=1)
                assert status["status"] == "ready" and status["result_count"] == 24
                assert status["has_more"] is True
                _, bounded, meta = cache.prepared_results("tenant-test", "oversized", filters, "test", page=1)
                assert len(bounded) == 24 and meta["has_more"] is True

            # Explicit source metadata wins over the row-count heuristic in
            # both directions: a short page can have a next page, and a full
            # page can be the final page.
            assert api_client._property_pagination(
                {"data": {"list": [raw(1)], "pagination": {"hasMore": True}}},
                page=1, limit=7, row_count=1) == {"has_more": True, "source": "metadata"}
            assert api_client._property_pagination(
                {"data": {"list": [raw(1)]}, "meta": {"totalPages": 1}},
                page=1, limit=7, row_count=7) == {"has_more": False, "source": "metadata"}

            def explicit_metadata(_filters, page=1, limit=7, source=None):
                return {"status": True, "list": [raw(page)],
                        "pagination": {"has_more": page == 1}}

            with patch.object(api_client, "fetch_properties", side_effect=explicit_metadata):
                first = cache.prepare_link_cache("tenant-test", "metadata", filters,
                                                 "test", page=1, limit=7)
                second = cache.prepare_link_cache("tenant-test", "metadata", filters,
                                                  "test", page=2, limit=7)
                assert first["has_more"] is True
                assert second["has_more"] is False

        print("LINK_SOURCE_PAGINATION_SMOKE: PASS (0/1/24/25/48/49/100/101/150, bounded pages, metadata, order, has_more)")


if __name__ == "__main__":
    main()
