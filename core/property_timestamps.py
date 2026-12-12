"""Public source timestamps, never inferred from creation or modification."""
from datetime import datetime, timezone


def aware_datetime(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.utcoffset() is not None else None


def source_timestamps(raw):
    updated = aware_datetime(raw.get("updatedAt"))
    # The public source contract does not establish a publication event or
    # whether re-publishing resets any timestamp.
    return {"published_at": None, "updated_at": updated.isoformat() if updated else None}
