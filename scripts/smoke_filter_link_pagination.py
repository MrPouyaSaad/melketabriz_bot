"""Focused pagination regression test for filter deep-links."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot.state import UserState
import bot.flows.search as search
import bot.share_links as share_links


async def main() -> None:
    original_send = search.send_text
    original_get = share_links.get_prepared_link_results
    search.send_text = lambda *_args, **_kwargs: asyncio.sleep(0)
    original_fetch = search.fetch_properties
    original_log = search._log
    search._log = lambda *_args, **_kwargs: None
    cases = (24, 25, 48, 49, 150)
    try:
        # Exercise the actual Bale search fetch loop, including the source's
        # authoritative has_more flag.  A duplicate on page 1 must not make a
        # short deduplicated batch terminate a 126-result search.
        for total in (24, 25, 48, 49, 120, 126):
            rows = [{"code": str(index + 1)} for index in range(total)]
            calls = []

            def fake_fetch(_filters, page=1, limit=24, source=None):
                calls.append(page)
                start = (page - 1) * limit
                page_rows = rows[start:start + limit]
                if page == 1 and total > 24:
                    page_rows = page_rows + [page_rows[0]]
                return {
                    "status": True,
                    "list": page_rows,
                    "pagination": {"has_more": page < (total + 23) // 24},
                }

            search.fetch_properties = fake_fetch
            state = UserState(send_filters={"trade": "خرید"})
            received = await search._fetch_all_properties(state)
            assert len(received) == total
            assert len({item["code"] for item in received}) == total
            assert calls == list(range(1, (total + 23) // 24 + 1))

        for total in cases:
            page_rows = {}
            for index in range(total):
                page_rows.setdefault(index // 24 + 1, []).append({"code": str(index + 1)})
            max_page = max(page_rows)
            if total % 24 == 0:
                page_rows[max_page + 1] = []
            calls = []
            filters = {"trade": "خرید", "ptype": "آپارتمان", "price_min": 100}
            link = {"bot_id": "test_bot", "short_id": f"page-{total}", "environment": "test", "filters": filters}

            def fake_get(current_link, page=1):
                assert current_link["filters"] == filters
                calls.append(page)
                return "ready" if page_rows.get(page) else "ready_empty", page_rows.get(page, []), {"page": page, "limit": 24}

            share_links.get_prepared_link_results = fake_get
            state = UserState(share_link=link, send_page=1, send_link_has_more=True)
            state.send_link_seen_codes = {str(row["code"]) for row in page_rows.get(1, [])}
            received = list(page_rows.get(1, []))
            while state.send_link_has_more:
                loaded = await search.load_next_link_page(77, 88, state)
                if not loaded:
                    break
                received.extend(state.send_buffer)
            codes = [row["code"] for row in received]
            assert len(codes) == total and len(set(codes)) == total
            assert calls == list(range(2, max_page + 1 + (1 if total % 24 == 0 else 0)))
            assert state.send_page == max_page + (1 if total % 24 == 0 else 0)

        # A temporary failure does not terminate the link or advance its page.
        attempts = []
        def flaky_get(_link, page=1):
            attempts.append(page)
            if len(attempts) == 1:
                return "error", [], {"page": page}
            return "ready", [{"code": "25"}], {"page": page, "limit": 24}

        share_links.get_prepared_link_results = flaky_get
        state = UserState(share_link={"filters": {"x": 1}}, send_page=1, send_link_has_more=True)
        state.send_link_seen_codes = {str(index) for index in range(1, 25)}
        assert not await search.load_next_link_page(77, 88, state)
        assert state.send_page == 1 and state.send_link_has_more
        assert await search.load_next_link_page(77, 88, state)
        assert state.send_page == 2 and state.send_buffer == [{"code": "25"}]
    finally:
        search.send_text = original_send
        search.fetch_properties = original_fetch
        search._log = original_log
        share_links.get_prepared_link_results = original_get
    print("FILTER_LINK_PAGINATION_SMOKE: PASS (24/25/48/49/150, filters, dedupe, retry)")


if __name__ == "__main__":
    asyncio.run(main())
