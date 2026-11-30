"""Access policy and feature flags for the Divar collector.

The collector is disabled by default and only reads public, authorized pages.
Any access restriction (401/403/429/CAPTCHA/challenge) stops the source
immediately. Circumvention of access limits is never permitted.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from lxml import etree, html

# Bumped whenever the access policy or permitted behavior changes.
POLICY_VERSION = "divar-policy-2"

# HTTP statuses that must stop the source immediately, with no circumvention.
BLOCKING_STATUSES = frozenset({401, 403, 429})

# Visible instructions only: never search script/configuration text for these.
CHALLENGE_MARKERS = (
    "attention required",
    "access denied",
    "guvenlik",
    "are you a robot",
    "unusual traffic",
    "checking your browser",
    "just a moment",
    "verify you are human",
    "verify that you are human",
    "complete the captcha",
    "solve the captcha",
    "ربات نیستید",
    "ربات نیستم",
)

# Exact DOM identifiers for challenge pages, not generic widget containers.
_CHALLENGE_ELEMENTS = frozenset({
    "cf-challenge", "cf-challenge-running", "challenge-form", "challenge-stage",
    "captcha-page", "captcha_challenge", "captcha-challenge",
})
_ACTIVE_CHALLENGE_SCRIPT = re.compile(
    r"(?:window\s*\.\s*)?__challenge\s*=\s*['\"]captcha['\"]"
    r"|(?:window\s*\.\s*)?_cf_chl_opt\s*=\s*\{", re.I,
)

# Challenge markers are not always in the first 2 KiB (Divar can place the
# challenge script/body well past the head). Scan a larger but still bounded
# window so a CAPTCHA is never mistaken for an empty results page.
CHALLENGE_SCAN_BYTES = 4 * 1024 * 1024  # matches the fetcher's response ceiling

# Terminal stop reasons recorded on a job. Only the first two mean the source
# was fully traversed; the rest must never be shown as complete coverage.
STOP_REASONS = frozenset({
    "END_CONFIRMED",
    "NO_NEXT_PAGE",
    "POSSIBLE_END_UNCONFIRMED",
    "SAFETY_LIMIT_REACHED",
    "BLOCKED_BY_SOURCE",
    "PARSER_SCHEMA_CHANGED",
    "CURSOR_INVALID",
    "NETWORK_ERROR",
    "CANCELLED",
})

DEFINITIVE_END_REASONS = frozenset({"END_CONFIRMED", "NO_NEXT_PAGE"})


def _flag(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


def enabled() -> bool:
    """Master switch. The collector is disabled unless explicitly turned on."""
    return _flag("DIVAR_COLLECTOR_ENABLED", "0")


def live_fetch_enabled() -> bool:
    """Live network fetching is disabled by default, even when enabled()."""
    return enabled() and _flag("DIVAR_COLLECTOR_LIVE_FETCH", "0")


def browser_renderer_enabled() -> bool:
    """Optional JS rendering is opt-in and requires live fetch to be allowed."""
    return live_fetch_enabled() and _flag("DIVAR_COLLECTOR_BROWSER", "0")


def request_interval_seconds() -> float:
    """Conservative, configurable per-host request interval."""
    try:
        return max(0.5, min(float(os.getenv("DIVAR_COLLECTOR_REQUEST_INTERVAL", "2")), 3600))
    except ValueError:
        return 2.0


def max_concurrency() -> int:
    try:
        return max(1, min(int(os.getenv("DIVAR_COLLECTOR_CONCURRENCY", "1")), 4))
    except ValueError:
        return 1


def policy_snapshot() -> dict:
    """Serializable policy state stored on each job for auditability."""
    return {
        "policy_version": POLICY_VERSION,
        "enabled": enabled(),
        "live_fetch_enabled": live_fetch_enabled(),
        "browser_renderer_enabled": browser_renderer_enabled(),
        "request_interval_seconds": request_interval_seconds(),
        "max_concurrency": max_concurrency(),
        "blocking_statuses": sorted(BLOCKING_STATUSES),
    }


@dataclass(frozen=True)
class AccessDecision:
    """Result of inspecting a fetched response for access restrictions."""

    blocked: bool
    error_code: str  # BLOCKED_BY_SOURCE, CHALLENGE_DETECTED, or "" when allowed
    http_status: int | None = None

    @property
    def stop_reason(self) -> str:
        return "BLOCKED_BY_SOURCE" if self.blocked else ""


def challenge_marker(body_sample: str) -> str | None:
    """Classify challenge structure/instructions, ignoring client configuration.

    Inspect the entire bounded response, including challenges after stale cards.
    Listing presence never overrides source protection. Parsing here is offline:
    lxml does not execute scripts or load referenced resources.
    """
    if not body_sample:
        return None
    sample = body_sample[:CHALLENGE_SCAN_BYTES]
    try:
        tree = html.fromstring(sample)
    except (etree.ParserError, ValueError):
        return None
    for node in tree.iter("script"):
        if "/cdn-cgi/challenge-platform/" in (node.get("src") or "").lower():
            return "cf-challenge"
        if (node.get("type") or "").lower() not in {"application/json", "application/ld+json"}:
            if _ACTIVE_CHALLENGE_SCRIPT.search(node.text or ""):
                return "captcha"
    # Remove nonvisible data before inspecting DOM attributes or instructions.
    for node in tree.xpath("//script | //style | //template | //comment() | //*[@hidden or @aria-hidden='true']"):
        parent = node.getparent()
        if parent is not None:
            # Preserve any visible tail text following a hidden/config node.
            tail = node.tail or ""
            previous = node.getprevious()
            if previous is not None:
                previous.tail = (previous.tail or "") + tail
            else:
                parent.text = (parent.text or "") + tail
            parent.remove(node)
        elif node is tree:
            return None
    for node in tree.iter():
        identifiers = set((node.get("id") or "").lower().split())
        identifiers.update((node.get("class") or "").lower().split())
        matched = identifiers & _CHALLENGE_ELEMENTS
        if matched:
            return sorted(matched)[0]
        if node.tag in {"title", "h1", "h2"} and node.text_content().strip().lower() == "captcha":
            return "captcha"
    lowered = " ".join(tree.text_content().lower().split())
    for marker in CHALLENGE_MARKERS:
        if marker in lowered:
            return marker
    return None


def inspect_response(status_code: int | None, body_sample: str = "") -> AccessDecision:
    """Decide whether a response is allowed or must stop the source.

    Never retries or circumvents: the caller must stop the job on ``blocked``.
    A CAPTCHA/challenge is detected across the bounded scan window (not only the
    response head) so it is never misclassified as an empty page or a normal end.
    """
    if status_code in BLOCKING_STATUSES:
        return AccessDecision(True, "BLOCKED_BY_SOURCE", status_code)
    if status_code is not None and 200 <= status_code < 400:
        if challenge_marker(body_sample):
            return AccessDecision(True, "CHALLENGE_DETECTED", status_code)
        return AccessDecision(False, "", status_code)
    # Any other unexpected status is treated conservatively as a block.
    return AccessDecision(True, "BLOCKED_BY_SOURCE", status_code)
