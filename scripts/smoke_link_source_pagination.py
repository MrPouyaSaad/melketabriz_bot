"""Offline end-to-end pagination contract test for saved filter links."""
from __future__ import annotations

import sys
import tempfile
import importlib
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot import api_client, images, share_links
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
        cases = (12, 24, 25, 48, 49, 72, 120, 126)
        with patch.object(cache, "_source", return_value=source), \
             patch.object(api_client, "fetch_images_by_code", return_value=([], "empty")), \
             patch.object(images, "download_property_images_sync", return_value=([], "")):
            for total in cases:
                rows = [raw(index) for index in range(total)]
                expected_pages = max(1, (total + 23) // 24)
                seen_filters = []
                seen_pages = []

                def fetch(_filters, page=1, limit=24, source=None):
                    seen_filters.append(dict(_filters))
                    seen_pages.append(page)
                    start = (page - 1) * limit
                    return {
                        "status": True,
                        "list": rows[start:start + limit],
                        "pagination": {
                            "has_more": page < expected_pages,
                            "total_pages": expected_pages,
                            "total_count": total,
                        },
                    }

                short_id = f"case-{total}"
                with patch.object(api_client, "fetch_properties", side_effect=fetch):
                    status = cache.prepare_all_link_pages("tenant-test", short_id, filters, "test")
                assert status["status"] == "ready"
                assert status["pagination_complete"] is True
                assert status["total_pages"] == expected_pages
                assert status["total_count"] == total
                assert seen_pages == list(range(1, expected_pages + 1))
                assert seen_filters and all(value == seen_filters[0] for value in seen_filters)
                all_rows = []
                for page in range(1, expected_pages + 1):
                    current_status, current_rows, meta = cache.prepared_results(
                        "tenant-test", short_id, filters, "test", page=page)
                    assert current_status in {"ready", "ready_empty"}
                    assert meta["pagination_complete"] is True
                    all_rows.extend(current_rows)
                assert [item["code"] for item in all_rows] == [str(i) for i in range(total)]
                assert len(all_rows) == total
                link = {"bot_id": "tenant-test", "short_id": short_id,
                        "filters": filters, "environment": "test"}
                link_status, link_rows, link_meta = share_links.get_prepared_link_results(link, 1)
                assert link_status in {"ready", "ready_empty"}
                assert len(link_rows) == total
                assert len({item["code"] for item in link_rows}) == total
                assert link_meta["result_count"] == total
                assert link_meta["total_count"] == total
                assert link_meta["has_more"] is False
                assert cache.link_status(
                    "tenant-test", short_id, filters, "test",
                )["result_count"] == total

            # A stale one-page cache is not exposed as a complete search.
            def oversized(_filters, page=1, limit=24, source=None):
                return {"status": True, "list": [raw(index) for index in range(100)]}

            with patch.object(api_client, "fetch_properties", side_effect=oversized):
                status = cache.prepare_link_cache("tenant-test", "oversized", filters,
                                                  "test", page=1)
                assert status["status"] == "ready" and status["result_count"] == 24
                assert status["has_more"] is True
                old_status, old_rows, _ = cache.prepared_results(
                    "tenant-test", "oversized", filters, "test", page=1)
                assert old_status == "not_prepared" and old_rows == []

            # Explicit metadata can advertise another page after a short page.
            pagination = api_client._property_pagination(
                {"data": {"list": [raw(1)], "pagination": {"hasMore": True}}},
                page=1, limit=7, row_count=1)
            assert pagination["has_more"] is True and pagination["source"] == "metadata"
            pagination = api_client._property_pagination(
                {"data": {"list": [raw(1)]}, "meta": {"totalPages": 1}},
                page=1, limit=7, row_count=7)
            assert pagination["has_more"] is False
            assert pagination["total_pages"] == 1

            # Missing metadata falls back to bounded row counts and still
            # requests a short final page.
            fallback_pages = []

            def no_metadata(_filters, page=1, limit=24, source=None):
                fallback_pages.append(page)
                return {"status": True, "list": [raw(index) for index in range(25)[(page - 1) * limit:page * limit]]}

            with patch.object(api_client, "fetch_properties", side_effect=no_metadata):
                status = cache.prepare_all_link_pages("tenant-test", "no-metadata", filters, "test")
            assert status["status"] == "ready" and status["total_count"] == 25
            assert fallback_pages == [1, 2]

            # Cross-page duplicates are removed without changing source order.
            def duplicates(_filters, page=1, limit=24, source=None):
                if page == 1:
                    return {"status": True, "list": [raw(index) for index in range(24)],
                            "pagination": {"has_more": True}}
                return {"status": True, "list": [raw(23), raw(24)],
                        "pagination": {"has_more": False}}

            duplicate_link = {"bot_id": "tenant-test", "short_id": "duplicates",
                              "filters": filters, "environment": "test"}
            with patch.object(api_client, "fetch_properties", side_effect=duplicates) as duplicate_fetch:
                status = cache.prepare_all_link_pages("tenant-test", "duplicates", filters, "test")
                assert status["status"] == "ready" and status["total_count"] == 25
                _, second_page, _ = cache.prepared_results(
                    "tenant-test", "duplicates", filters, "test", page=2)
                assert [item["code"] for item in second_page] == ["24"]
                status, unique_rows, meta = share_links.get_prepared_link_results(duplicate_link, 1)
                assert status == "ready" and len(unique_rows) == 25
                assert len({item["code"] for item in unique_rows}) == 25
                assert meta["result_count"] == 25
                assert duplicate_fetch.call_count == 2

            # Page-two failures and repeated pages invalidate page one.
            def page_two_error(_filters, page=1, limit=24, source=None):
                if page == 2:
                    return {"status": False}
                return {"status": True, "list": [raw(index) for index in range(24)],
                        "pagination": {"has_more": True}}

            failed_link = {"bot_id": "tenant-test", "short_id": "page-error",
                           "filters": filters, "environment": "test"}
            with patch.object(api_client, "fetch_properties", side_effect=page_two_error):
                status = cache.prepare_all_link_pages("tenant-test", "page-error", filters, "test")
                assert status["status"] == "error"
                failed_status, failed_rows, _ = cache.prepared_results(
                    "tenant-test", "page-error", filters, "test", page=1)
                assert failed_status == "not_prepared" and failed_rows == []
                status, failed_rows, meta = share_links.get_prepared_link_results(failed_link, 1)
                assert status == "error" and failed_rows == []
                assert meta["pagination_complete"] is False

            def repeated_page(_filters, page=1, limit=24, source=None):
                return {"status": True, "list": [raw(index) for index in range(24)],
                        "pagination": {"has_more": True}}

            with patch.object(api_client, "fetch_properties", side_effect=repeated_page):
                status = cache.prepare_all_link_pages("tenant-test", "repeated", filters, "test")
            assert status["status"] == "error"
            assert status["pagination_complete"] is False

            def inconsistent_metadata(_filters, page=1, limit=24, source=None):
                return {"status": True, "list": [raw(index) for index in range(24)],
                        "pagination": {"has_more": True, "total_pages": 1}}

            with patch.object(api_client, "fetch_properties", side_effect=inconsistent_metadata):
                status = cache.prepare_all_link_pages("tenant-test", "inconsistent", filters, "test")
            assert status["status"] == "error"

            # Exercise the real fetch_properties request builder: all query
            # filters survive while only the page number advances.
            request_rows = [raw(index) for index in range(49)]
            requests = []

            def property_api(params, source=None):
                requests.append(dict(params))
                page = int(params["page"])
                start = (page - 1) * int(params["limit"])
                return {"status": True, "data": {
                    "list": request_rows[start:start + int(params["limit"])],
                    "meta": {"totalPages": 3, "total": 49},
                }}

            with patch.object(api_client, "_property_api_get", side_effect=property_api):
                status = cache.prepare_all_link_pages(
                    "tenant-test", "real-request-builder",
                    {"mode": "filters", "trade": "خرید", "price_min": 123},
                    "test", source_override=source,
                )
            assert status["status"] == "ready" and status["total_count"] == 49
            assert [request["page"] for request in requests] == [1, 2, 3]
            assert all(request["limit"] == 24 for request in requests)
            stable_filters = [{key: value for key, value in request.items() if key not in {"page", "limit"}}
                              for request in requests]
            assert stable_filters and all(value == stable_filters[0] for value in stable_filters)

            # Completed multi-page snapshots are served without another source call.
            link = {"bot_id": "tenant-test", "short_id": "case-120", "filters": filters,
                    "environment": "test"}
            with patch.object(api_client, "fetch_properties") as source_fetch:
                status, page_rows, meta = share_links.get_prepared_link_results(link, 1)
            assert status == "ready" and len(page_rows) == 120
            assert len({item["code"] for item in page_rows}) == 120
            assert meta["total_count"] == 120 and meta["total_pages"] == 5
            assert meta["result_count"] == 120 and meta["has_more"] is False
            source_fetch.assert_not_called()

            # A process restart can reconstruct the whole link from durable page snapshots.
            restarted_cache = importlib.reload(cache)
            restarted_cache.BASE_DIR = Path(folder)
            restarted_share_links = importlib.reload(share_links)
            with patch.object(restarted_cache, "_source", return_value=source), \
                 patch.object(api_client, "fetch_properties") as source_fetch:
                status, page_rows, meta = restarted_share_links.get_prepared_link_results(link, 1)
            assert status == "ready" and len(page_rows) == 120
            assert meta["result_count"] == 120 and meta["total_pages"] == 5
            source_fetch.assert_not_called()

            # Code collections remain a single lookup/cache operation.
            with patch.object(cache, "prepare_link_cache", return_value={"status": "ready"}) as code_prepare:
                status = cache.prepare_all_link_pages(
                    "tenant-test", "multi-code", {"mode": "codes", "codes": ["1", "2"]}, "test")
            assert status["status"] == "ready"
            code_prepare.assert_called_once()

            # API memory-cache hits preserve page totals and termination metadata.
            api_source = {"source_id": "memory-pagination-test", "source_version": "1",
                          "search_ttl_seconds": 3600}
            api_filters = {"trade": "pagination-memory-probe"}
            api_payload = {"status": True, "data": {"list": [raw(900)],
                           "pagination": {"hasMore": False, "totalPages": 1, "total": 1}}}
            with patch.object(api_client, "_property_api_get", return_value=api_payload) as api_get:
                first = api_client.fetch_properties(api_filters, source=api_source)
                second = api_client.fetch_properties(api_filters, source=api_source)
            assert first["pagination"] == second["pagination"]
            assert second["pagination"]["total_pages"] == 1
            api_get.assert_called_once()

        print("LINK_SOURCE_PAGINATION_SMOKE: PASS (12/24/25/48/49/72/120/126, filters, cache, restart, duplicates, fallback, errors, multi-code)")


if __name__ == "__main__":
    main()
