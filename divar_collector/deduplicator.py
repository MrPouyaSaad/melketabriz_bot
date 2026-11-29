"""Deduplicate posts by source_post_id and track price/spec changes.

The post id is the identity key. A repeat sighting never creates a new post row;
it advances last_seen and appends an observation. Price changes are recorded as
observations; important spec changes are flagged by comparing normalized fields.
Re-running a page is idempotent because the key is the post id.
"""
from __future__ import annotations

from decimal import Decimal

from .store import digest

# Fields whose change is considered an important, trackable spec change.
TRACKED_SPEC_FIELDS = ("area_sqm", "build_year", "rooms", "floor",
                       "total_floors", "price_amount_normalized", "price_unit")


def observation_fingerprint(*, price_normalized=None, title=None, detail=None):
    """Stable hash of an observation's salient values for change detection."""
    return digest({
        "price": str(price_normalized) if price_normalized is not None else None,
        "title": title,
        "detail": detail,
    })


def spec_fingerprint(fields):
    return digest({name: _norm(fields.get(name)) for name in TRACKED_SPEC_FIELDS})


def _norm(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        # Compare by numeric value, not scale (155 == 155.0000).
        normalized = value.normalize()
        return format(normalized, "f")
    return str(value)


def classify_change(previous, current):
    """Return a change descriptor between two normalized field maps."""
    if previous is None:
        return {"type": "initial", "fields": []}
    changed = []
    for name in TRACKED_SPEC_FIELDS:
        before = _norm(previous.get(name))
        after = _norm(current.get(name))
        if before != after:
            changed.append({"field": name, "from": before, "to": after})
    return {"type": "changed" if changed else "unchanged", "fields": changed}


def is_duplicate(existing_post, source_post_id):
    """True when a post with this id already exists."""
    return existing_post is not None and existing_post.source_post_id == source_post_id