"""Short-lived, deadline-bounded selection process; no polling or scheduling."""
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import property_selection as selection


def select_page(request):
    common = {"page": request["page"], "page_size": request["page_size"]}
    if request.get("saved_link"):
        return selection.select_saved_link(request["bot_id"], request["saved_link"], include_details=True, **common)
    if request.get("codes") is not None:
        return selection.select_codes(request["bot_id"], request["codes"], batch_size=4, concurrency=2,
                                      include_details=True, **common)
    return selection.select_filters(request["bot_id"], request.get("filters") or {}, include_details=True, **common)


if __name__ == "__main__":
    value = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    result = asdict(select_page(value))
    Path(sys.argv[2]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
