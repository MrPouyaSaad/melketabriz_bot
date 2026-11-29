"""Access policy and feature flags for the Divar collector.

The collector is disabled by default and only reads public, authorized pages.
Any access restriction (401/403/429/CAPTCHA/challenge) stops the source
immediately. Circumvention of access limits is never permitted.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

# Bumped whenever the access policy or permitted behavior changes.
POLICY_VERSION = "divar-policy-1"

# HTTP statuses that must stop the source immediately, with no circumvention.
BLOCKING_STATUSES = frozenset({401, 403, 429})

# Substrings that indicate a CAPTCHA / bot-challenge / access-denied page.
CHALLENGE_MARKERS = (
    "captcha",
    "cf-challenge",
    "cf_chl",
    "attention required",
    "access denied",
    "guvenlik",
    "are you a robot",
    "unusual traffic",
)

# Challenge markers are not always in the first 2 KiB (Divar can place the
# challenge script/body well past the head). Scan a larger but still bounded
# window so a CAPTCHA is never mistaken for an empty results page.
CHALLENGE_SCAN_BYTES = 128 * 1024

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
    """Return the matched challenge marker within the bounded scan window, or None.

    The window is intentionally larger than the response head so a CAPTCHA that
    Divar embeds later in the document is still detected before any parsing.
    """
    if not body_sample:
        return None
    lowered = body_sample[:CHALLENGE_SCAN_BYTES].lower()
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