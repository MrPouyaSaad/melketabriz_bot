"""Consumer-side selection from existing MCP search results."""
from datetime import timedelta

from core.property_timestamps import aware_datetime


def select_recent(pages, run_at):
    if run_at.utcoffset() is None:
        raise ValueError("run_at must include timezone")
    cutoff = run_at - timedelta(minutes=60)
    incomplete = {"status": "incomplete", "codes": []}
    selected = {}
    snapshot = None
    previous = None
    for number, page in enumerate(pages, start=1):
        if (page.get("status") != "complete" or page.get("scope") != "published_only"
                or page.get("page") != number or "next_page" not in page
                or page.get("applied_filters") != {"area_ids": [], "sort": "updated_at_desc"}
                or not page.get("snapshot") or (snapshot is not None and page["snapshot"] != snapshot)
                or page.get("next_page") not in (None, number + 1)):
            return incomplete
        snapshot = page["snapshot"]
        reached_cutoff = False
        for row in page["items"]:
            timestamp = aware_datetime(row.get("updated_at"))
            if timestamp is None:
                continue
            if previous is not None and timestamp > previous:
                return incomplete
            previous = timestamp
            if timestamp < cutoff:
                reached_cutoff = True
                continue
            code = str(row.get("code") or "")
            if code and timestamp <= run_at:
                selected.setdefault(code, None)
        if reached_cutoff or page["next_page"] is None or len(selected) >= 10:
            return {"status": "complete", "codes": list(selected)[:10]}
    return incomplete


def filing_handoff(search, run_at):
    """Consume the existing search tool as filing, returning only codes."""
    def pages():
        request = {"query": {"sort": "updated_at_desc"}, "page": 1, "limit": 50}
        for _ in range(100):
            try:
                response = search(**request)
            except (OSError, ValueError):
                return
            yield response
            request = response.get("next_request")
            if not request:
                return

    return select_recent(pages(), run_at)
