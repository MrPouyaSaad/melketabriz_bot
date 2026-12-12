"""Deterministic content-based recommendation engine for Central AI Chat.

V1: explicit Like feedback only (no LLM, no implicit view signals).
Hard filtering (transaction, areas, budget, area, publishability) happens in
the existing search layer before this engine sees candidates; the engine only
ranks the already-eligible pool and must never resurrect excluded listings.
"""
from __future__ import annotations

import statistics
from collections import Counter

ALGO_VERSION = "rec-v2"

PYRAMID_STAGES = ("discovery", "refinement", "precision", "final")

STAGE_CONFIG = {
    "discovery": {"target": 6, "diversity": 0.25, "explore_slots": 0},
    "refinement": {"target": 4, "diversity": 0.12, "explore_slots": 1},
    "precision": {"target": 2, "diversity": 0.05, "explore_slots": 0},
    "final": {"target": 2, "diversity": 0.0, "explore_slots": 0},
}

RECOMMENDATION_CONFIG = {
    "algo_version": ALGO_VERSION,
    "batch_size": 3,
    "exploit_slots": 2,
    "stages": STAGE_CONFIG,
    "weights": {"similarity": 0.50, "needs": 0.25, "quality": 0.15, "diversity": 0.10},
    "explore_min_needs": 0.35,
    "max_events": 100,
    "max_batches": 50,
}


def stage_target(stage, config=None):
    config = config or RECOMMENDATION_CONFIG
    stages = config.get("stages") or STAGE_CONFIG
    entry = stages.get(stage) or STAGE_CONFIG["discovery"]
    return int(entry.get("target") or 6)


def next_stage(stage):
    try:
        index = PYRAMID_STAGES.index(stage)
    except ValueError:
        return PYRAMID_STAGES[0]
    return PYRAMID_STAGES[index + 1] if index + 1 < len(PYRAMID_STAGES) else None


def top_similarity(cards, liked_cards):
    """Best similarity between any shown card and any liked card (or None)."""
    liked_cards = [card for card in (liked_cards or []) if card and card.get("code")]
    if not liked_cards:
        return None
    best = None
    for card in cards or []:
        if not card:
            continue
        for liked in liked_cards:
            value = listing_similarity(card, liked)
            if value is not None and (best is None or value > best):
                best = value
    return best


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _closeness(a, b):
    a, b = _num(a), _num(b)
    if a is None or b is None or max(a, b) <= 0:
        return None
    return max(0.0, 1.0 - abs(a - b) / max(a, b))


def _equal_score(a, b):
    if a in (None, "") or b in (None, ""):
        return None
    return 1.0 if str(a) == str(b) else 0.0


def listing_similarity(a, b):
    """Weighted feature similarity in [0, 1]; None when nothing comparable."""
    pairs = (
        (_equal_score(a.get("area_name"), b.get("area_name")), 3.0),
        (_closeness(a.get("price"), b.get("price")), 2.0),
        (_closeness(a.get("space"), b.get("space")), 2.0),
        (_equal_score(a.get("rooms"), b.get("rooms")), 1.5),
        (_closeness(a.get("floor"), b.get("floor")), 1.0),
        (_equal_score(a.get("units_per_floor"), b.get("units_per_floor")), 0.5),
        (_equal_score(a.get("build_type"), b.get("build_type")), 1.0),
        (_equal_score(a.get("doc_type"), b.get("doc_type")), 1.0),
    )
    total = sum(score * weight for score, weight in pairs if score is not None)
    weight_sum = sum(weight for score, weight in pairs if score is not None)
    return total / weight_sum if weight_sum else None


def _range_fit(value, low, high):
    value = _num(value)
    if value is None:
        return None
    low = 0.0 if low is None else float(low)
    high = float("inf") if high is None else float(high)
    if low <= value <= high:
        if high == float("inf") or high <= low:
            return 1.0
        middle = (low + high) / 2
        half = (high - low) / 2
        return 0.8 + 0.2 * (1.0 - abs(value - middle) / half)
    distance = (low - value) if value < low else (value - high)
    span = (high - low) if high != float("inf") and high > low else max(1.0, abs(value))
    return max(0.0, 0.5 - distance / span)


def needs_fit(card, needs):
    needs = needs or {}
    components = []
    price_fit = _range_fit(card.get("price"), needs.get("budget_min"), needs.get("budget_max"))
    if price_fit is not None:
        components.append(price_fit)
    space_fit = _range_fit(card.get("space"), needs.get("area_min"), needs.get("area_max"))
    if space_fit is not None:
        components.append(space_fit)
    areas = needs.get("area_names") or []
    if areas and card.get("area_name"):
        components.append(1.0 if card.get("area_name") in areas else 0.4)
    return sum(components) / len(components) if components else 0.5


def quality_score(card):
    score = 0.65
    if card.get("images"):
        score += 0.20
    unverified = card.get("unverified") or []
    score -= 0.05 * len(unverified)
    if _num(card.get("space")) is not None and _num(card.get("rooms")) is not None:
        score += 0.05
    return max(0.0, min(1.0, score))


def score_candidates(candidates, liked_cards, needs):
    """Return scored dicts sorted best-first with deterministic tie-breaks."""
    liked_cards = [card for card in (liked_cards or []) if card and card.get("code")]
    scored = []
    for card in candidates or []:
        code = str(card.get("code") or "")
        if not code:
            continue
        similarities = [listing_similarity(card, liked) for liked in liked_cards]
        similarities = [value for value in similarities if value is not None]
        similarity = max(similarities) if similarities else None
        scored.append({
            "code": code,
            "card": card,
            "similarity": similarity,
            "needs": needs_fit(card, needs),
            "quality": quality_score(card),
        })
    scored.sort(key=lambda item: (-_base_score(item, bool(liked_cards)), item["code"]))
    return scored


def _base_score(item, has_likes):
    weights = RECOMMENDATION_CONFIG["weights"]
    if has_likes and item["similarity"] is not None:
        return (weights["similarity"] * item["similarity"] + weights["needs"] * item["needs"]
                + weights["quality"] * item["quality"])
    rest = weights["needs"] + weights["quality"]
    return (weights["needs"] / rest) * item["needs"] + (weights["quality"] / rest) * item["quality"]


def _diversity(item_card, selected_cards):
    if not selected_cards:
        return 0.5
    similarities = [listing_similarity(item_card, chosen) for chosen in selected_cards]
    similarities = [value for value in similarities if value is not None]
    if not similarities:
        return 0.5
    return 1.0 - max(similarities)


def _pick_greedy(scored_pool, count, has_likes, selected, diversity_weight=None):
    weights = RECOMMENDATION_CONFIG["weights"]
    diversity_w = weights["diversity"] if diversity_weight is None else diversity_weight
    picked = []
    remaining = list(scored_pool)
    for _ in range(min(count, len(remaining))):
        def rank(item):
            score = _base_score(item, has_likes) + diversity_w * _diversity(
                item["card"], [entry["card"] for entry in selected + picked])
            return (-score, item["code"])
        best = min(remaining, key=rank)
        remaining.remove(best)
        picked.append(best)
    return picked, remaining


def select_batch(candidates, liked_cards, needs, shown_ids, config=None):
    """Pick the next batch (list of candidate dicts) without repeating shown ids.

    With likes: exploit_slots greedy picks plus one exploration pick that is
    dissimilar to likes/selected but still fits the stated needs. Without
    likes: greedy picks with diversity so the first batches stay varied.
    """
    config = config or RECOMMENDATION_CONFIG
    shown = {str(code) for code in (shown_ids or []) if str(code)}
    pool = []
    seen = set()
    for card in candidates or []:
        code = str((card or {}).get("code") or "")
        if not code or code in shown or code in seen:
            continue
        seen.add(code)
        pool.append(card)
    if not pool:
        return []
    liked_cards = [card for card in (liked_cards or []) if card and card.get("code")]
    has_likes = bool(liked_cards)
    scored = score_candidates(pool, liked_cards, needs)
    batch_size = int(config.get("batch_size") or 3)
    selected, remaining = _pick_greedy(scored, batch_size, has_likes, [])
    if has_likes and len(selected) >= 2 and remaining:
        exploit, rest = selected[:2], selected[2:]
        selected = exploit
        remaining = rest + remaining

        def explore_rank(item):
            similarities = [listing_similarity(item["card"], liked) for liked in liked_cards]
            similarities += [listing_similarity(item["card"], entry["card"]) for entry in selected]
            similarities = [value for value in similarities if value is not None]
            dissimilarity = 1.0 - max(similarities) if similarities else 0.5
            needs_ok = 1.0 if item["needs"] >= float(config.get("explore_min_needs", 0.35)) else 0.0
            score = 0.6 * dissimilarity + 0.4 * _base_score(item, True)
            return (0 if needs_ok else 1, -score, item["code"])

        explore = min(remaining, key=explore_rank)
        selected.append(explore)
        remaining.remove(explore)
        while len(selected) < batch_size and remaining:
            extra, remaining = _pick_greedy(remaining, 1, has_likes, selected)
            selected.extend(extra)
    return [entry["card"] for entry in selected[:batch_size]]


def select_stage(candidates, liked_cards, needs, shown_ids, stage, config=None):
    """Pick one pyramid stage batch (list of candidate dicts, at most the stage target).

    Discovery favours controlled diversity so the customer can reveal taste.
    Refinement is similarity-led with a bounded exploration slot when likes
    exist. Precision and final are pure best-score picks (no diversity, no
    exploration). Shown ids are always excluded; pool order only comes from
    the hard-filtered candidate list, never from similar-but-unfiltered rows.
    """
    config = config or RECOMMENDATION_CONFIG
    stages = config.get("stages") or STAGE_CONFIG
    stage_cfg = stages.get(stage) or STAGE_CONFIG["discovery"]
    target = int(stage_cfg.get("target") or 6)
    shown = {str(code) for code in (shown_ids or []) if str(code)}
    pool, seen = [], set()
    for card in candidates or []:
        code = str((card or {}).get("code") or "")
        if not code or code in shown or code in seen:
            continue
        seen.add(code)
        pool.append(card)
    if not pool:
        return []
    liked_cards = [card for card in (liked_cards or []) if card and card.get("code")]
    has_likes = bool(liked_cards)
    scored = score_candidates(pool, liked_cards, needs)
    if stage in ("precision", "final"):
        return [entry["card"] for entry in scored[:target]]
    diversity_w = float(stage_cfg.get("diversity", 0.10))
    explore_slots = int(stage_cfg.get("explore_slots") or 0) if has_likes else 0
    exploit_count = max(1, target - explore_slots)
    selected, remaining = _pick_greedy(scored, exploit_count, has_likes, [], diversity_weight=diversity_w)
    for _ in range(explore_slots):
        if not remaining:
            break

        def explore_rank(item):
            similarities = [listing_similarity(item["card"], liked) for liked in liked_cards]
            similarities += [listing_similarity(item["card"], entry["card"]) for entry in selected]
            similarities = [value for value in similarities if value is not None]
            dissimilarity = 1.0 - max(similarities) if similarities else 0.5
            needs_ok = 1.0 if item["needs"] >= float(config.get("explore_min_needs", 0.35)) else 0.0
            score = 0.6 * dissimilarity + 0.4 * _base_score(item, True)
            return (0 if needs_ok else 1, -score, item["code"])

        explore = min(remaining, key=explore_rank)
        selected.append(explore)
        remaining.remove(explore)
    while len(selected) < target and remaining:
        extra, remaining = _pick_greedy(remaining, 1, has_likes, selected, diversity_weight=diversity_w)
        selected.extend(extra)
    return [entry["card"] for entry in selected[:target]]


def build_taste_profile(liked_cards, liked_codes, shown_codes, batches, events, updated_at):
    liked_cards = [card for card in (liked_cards or []) if card]
    prices = [float(card["price"]) for card in liked_cards if _num(card.get("price")) is not None]
    spaces = [float(card["space"]) for card in liked_cards if _num(card.get("space")) is not None]
    areas = Counter(str(card.get("area_name")) for card in liked_cards if card.get("area_name"))
    rooms = Counter(str(card.get("rooms")) for card in liked_cards if _num(card.get("rooms")) is not None)
    return {
        "algo_version": RECOMMENDATION_CONFIG["algo_version"],
        "liked_codes": sorted({str(code) for code in (liked_codes or []) if str(code)}),
        "shown_codes": [str(code) for code in (shown_codes or []) if str(code)],
        "batches": list(batches or [])[-RECOMMENDATION_CONFIG["max_batches"]:],
        "events": list(events or [])[-RECOMMENDATION_CONFIG["max_events"]:],
        "updated_at": updated_at,
        "derived": {
            "areas": dict(areas.most_common()),
            "rooms": dict(rooms.most_common()),
            "price_median": statistics.median(prices) if prices else None,
            "space_median": statistics.median(spaces) if spaces else None,
        },
    }


def cycle_fingerprint(needs):
    needs = needs or {}
    return "|".join(str(needs.get(key)) for key in
                    ("budget_min", "budget_max", "area_min", "area_max", "property_type", "whole_city")) \
        + "||" + ",".join(sorted(str(area) for area in (needs.get("area_names") or [])))
