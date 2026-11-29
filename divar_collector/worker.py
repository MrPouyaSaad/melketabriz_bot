"""Independent Divar collector worker.

One active worker in v1. Claims one job, checks the feature flag/policy, fetches
public pages via the Phase B fetcher, parses cards, fetches permitted details,
normalizes, deduplicates and persists through the Phase A repository, recording a
checkpoint after each page. All parsing/normalization lives in Phase B modules;
this worker only orchestrates. Importing this module never starts anything.

Fetching is injected (``fetch`` callable) so tests run fully offline. In
production the default fetcher is used only when policy.live_fetch_enabled().
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from uuid import uuid4

from . import detail_fetcher, detail_parser, fetcher, normalizer, pagination, policy, queue, repository, result_parser
from .models import now
from .selectors import PARSER_VERSION


@dataclass
class RunLimits:
    max_pages: int = 30
    max_posts: int = 500
    max_runtime_seconds: float = 600
    max_detail_concurrency: int = 1
    detail_timeout: int = 15


@dataclass
class Worker:
    store: object
    guard: object = None  # callable(job)->bool; False blocks (policy/flag off)
    fetch: object = None  # callable(url, throttle)->FetchResult; injected in tests
    detail_fetch: object = None  # callable(url, throttle)->FetchResult; defaults to live detail fetcher
    identifier: str | None = None
    limits: RunLimits = field(default_factory=RunLimits)

    def __post_init__(self):
        self.id = self.identifier or uuid4().hex
        self.stop = threading.Event()
        self.last_prune = 0.0

    def log(self, event, **values):
        from . import monitor
        monitor.log_event(event, **values)

    # -- policy gate -------------------------------------------------------
    def _allowed(self, job):
        if not policy.enabled():
            return False
        if self.guard is not None and not self.guard(job):
            return False
        return True

    def _fetcher(self):
        if self.fetch is not None:
            return self.fetch
        # Default live fetcher is only reachable when policy explicitly allows it.
        def _live(url, throttle):
            return fetcher.fetch_public_page(url, throttle=throttle)
        return _live

    # -- single cycle ------------------------------------------------------
    def once(self):
        queue.recover(self.store)
        queue.heartbeat(self.store, self.id, "idle", 0)
        job = queue.claim(self.store, self.id)
        if job is None:
            return False
        queue.heartbeat(self.store, self.id, "running", 1)
        started = time.monotonic()
        try:
            if not self._allowed(job):
                # Policy/flag off: stop safely without fetching.
                queue.fail(self.store, job, "policy_disabled", retryable=False,
                           stop_reason="BLOCKED_BY_SOURCE")
                self.log("policy_disabled", job_id=job["job_id"])
                return True
            self._run_job(job, started)
        except queue.QueueError as exc:
            # Lease lost (cancel/pause/recovery) — never force a restart.
            self.log("job_fenced", job_id=job.get("job_id"), error_code=str(exc))
        except Exception:
            # A single job failure must not lose other jobs' data.
            self.log("job_error", job_id=job.get("job_id"), error_code="worker_exception")
            try:
                queue.record_error(self.store, job, stage="worker", error_code="worker_exception")
            except Exception:
                pass
            try:
                queue.fail(self.store, job, "worker_exception", retryable=True)
            except queue.QueueError:
                pass
        finally:
            queue.heartbeat(self.store, self.id, "idle", 0)
        self.log("job_cycle_done", job_id=job.get("job_id"),
                 duration_ms=int((time.monotonic() - started) * 1000))
        return True

    def _run_job(self, job, started):
        max_pages = min(job["max_pages"] or self.limits.max_pages, self.limits.max_pages)
        max_posts = job["max_posts"] or self.limits.max_posts
        deadline = started + (job["max_runtime_seconds"] or self.limits.max_runtime_seconds)

        checkpoint = _load_checkpoint(job.get("checkpoint"))
        state = checkpoint["pagination"]
        do_fetch = self._fetcher()

        url = job["search_url"]
        pages_this_run = 0
        new_posts_total = checkpoint["new_posts"]
        cards_total = checkpoint["cards_seen"]
        details_ok = checkpoint["details_ok"]
        stop_reason = pagination.POSSIBLE_END_UNCONFIRMED

        while pages_this_run < max_pages:
            if self.stop.is_set():
                stop_reason = "CANCELLED"
                break
            if time.monotonic() > deadline:
                stop_reason = "SAFETY_LIMIT_REACHED"
                break

            throttle = lambda: queue.rate_wait(self.store, job)
            result = do_fetch(url, throttle)

            if getattr(result, "blocked", False):
                # CAPTCHA / access restriction: stop before parsing, pagination or
                # completion. Never retry, never advance the checkpoint, never
                # claim a successful (or empty) extraction.
                reason = policy.challenge_marker(getattr(result, "body", "")) or result.block_code
                queue.record_error(self.store, job, stage="fetch",
                                   error_code=result.block_code,
                                   http_status=result.status_code,
                                   message=f"blocked reason={reason} url={url}")
                queue.fail(self.store, job, "BLOCKED_BY_SOURCE", retryable=False,
                           stop_reason="BLOCKED_BY_SOURCE")
                self.log("blocked_by_source", job_id=job["job_id"],
                         http_status=result.status_code, block_code=result.block_code,
                         reason=reason, url=url)
                return

            cards, skipped = result_parser.parse_cards(result.body)
            if result_parser.schema_anomaly(cards):
                queue.record_error(self.store, job, stage="parse", error_code="PARSER_SCHEMA_CHANGED")
                queue.fail(self.store, job, "PARSER_SCHEMA_CHANGED", retryable=False,
                           stop_reason="PARSER_SCHEMA_CHANGED")
                self.log("schema_changed", job_id=job["job_id"])
                return

            fresh = pagination.new_cards(cards, state)
            page_hash = pagination.page_hash(cards)
            pages_this_run += 1
            cards_total += len(cards)

            new_this_page = 0
            for card in fresh:
                if new_posts_total >= max_posts:
                    stop_reason = "SAFETY_LIMIT_REACHED"
                    break
                saved = repository.save_discovered_post(
                    self.store, job, source_post_id=card.post_id,
                    canonical_url=card.url, parser_version=PARSER_VERSION,
                    title_raw=card.title_raw, price_text_raw=card.price_text_raw)
                if saved["created"]:
                    new_posts_total += 1
                    new_this_page += 1
                if job["detail_fetch_enabled"]:
                    ok = self._fetch_detail(job, card, deadline)
                    details_ok += 1 if ok else 0

            queue.record_page(self.store, job, page_sequence=pages_this_run,
                              page_url=url, cards_count=len(cards),
                              new_cards_count=new_this_page,
                              response_status=result.status_code,
                              page_hash=page_hash)
            queue.checkpoint(self.store, job, pages_seen=checkpoint["pages_seen"] + pages_this_run,
                             cards_seen=cards_total, new_posts=new_posts_total,
                             details_fetched=details_ok,
                             state=_dump_checkpoint(state, new_posts_total, cards_total,
                                                    details_ok, checkpoint["pages_seen"] + pages_this_run))

            next_href = pagination.next_page_link(result.body)
            status = pagination.advance(state, cards, next_href=next_href,
                                        has_load_more=bool(pagination.load_more_control(result.body)),
                                        max_cycles=self.limits.max_pages)
            if status in (pagination.END_CONFIRMED, pagination.NO_NEXT_PAGE,
                          pagination.POSSIBLE_END_UNCONFIRMED,
                          pagination.SAFETY_LIMIT_REACHED):
                stop_reason = status
                break
            if status == pagination.CURSOR_INVALID:
                queue.record_error(self.store, job, stage="pagination", error_code="CURSOR_INVALID")
                stop_reason = "CURSOR_INVALID"
                break
            # NEXT_URL / LOAD_MORE: continue with the explicit public next URL.
            url = _absolute(next_href, url) if next_href else url
            if status == pagination.LOAD_MORE:
                # Without an explicit next URL we cannot advance safely.
                stop_reason = "POSSIBLE_END_UNCONFIRMED"
                break

        queue.complete(self.store, job, stop_reason=stop_reason)
        self.log("job_completed", job_id=job["job_id"], stop_reason=stop_reason,
                 pages=pages_this_run, cards=cards_total, new_posts=new_posts_total,
                 details_ok=details_ok)

    def _fetch_detail(self, job, card, deadline):
        try:
            throttle = lambda: queue.rate_wait(self.store, job)
            if self.detail_fetch is not None:
                result = self.detail_fetch(card.url, throttle=throttle)
            else:
                result = detail_fetcher.fetch_detail(card.url, timeout=self.limits.detail_timeout,
                                                     throttle=throttle)
            if getattr(result, "blocked", False):
                queue.record_error(self.store, job, stage="detail", post_id=card.post_id,
                                   error_code=result.block_code, http_status=result.status_code)
                return False
            detail = detail_parser.parse_detail(result.body, post_id=card.post_id)
            fields = detail_parser.detail_to_fields(detail)
            repository.save_discovered_post(
                self.store, job, source_post_id=card.post_id, canonical_url=card.url,
                parser_version=PARSER_VERSION, fields=fields)
            return True
        except fetcher.FetchError as exc:
            queue.record_error(self.store, job, stage="detail", post_id=card.post_id,
                               error_code=exc.code, http_status=exc.http_status)
            return False
        except queue.QueueError:
            raise
        except Exception:
            queue.record_error(self.store, job, stage="detail", post_id=card.post_id,
                               error_code="detail_error")
            return False

    # -- loop --------------------------------------------------------------
    def run(self):
        try:
            while not self.stop.is_set():
                try:
                    worked = self.once()
                    self.stop.wait(0.1 if worked else 0.5)
                except Exception:
                    # Never log connection strings or private data.
                    self.log("database_unavailable")
                    self.store.engine.dispose()
                    self.stop.wait(2)
        finally:
            try:
                queue.heartbeat(self.store, self.id, "stopped", 0)
            except Exception:
                pass


def _absolute(href, base):
    if not href:
        return base
    if href.startswith("http://") or href.startswith("https://"):
        return href
    from urllib.parse import urlsplit
    parts = urlsplit(base)
    return f"{parts.scheme}://{parts.netloc}{href if href.startswith('/') else '/' + href}"


def _load_checkpoint(raw):
    from .store import encode
    if not raw:
        return {"pagination": pagination.PageState(), "new_posts": 0,
                "cards_seen": 0, "details_ok": 0, "pages_seen": 0}
    import json
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        data = {}
    pg = pagination.PageState()
    saved = data.get("pagination") or {}
    pg.page_sequence = saved.get("page_sequence", 0)
    pg.seen_page_hashes = set(saved.get("seen_page_hashes", []))
    pg.seen_post_ids = set(saved.get("seen_post_ids", []))
    pg.seen_cursors = set(saved.get("seen_cursors", []))
    pg.last_post_id = saved.get("last_post_id")
    pg.no_change_cycles = saved.get("no_change_cycles", 0)
    return {"pagination": pg, "new_posts": data.get("new_posts", 0),
            "cards_seen": data.get("cards_seen", 0), "details_ok": data.get("details_ok", 0),
            "pages_seen": data.get("pages_seen", 0)}


def _dump_checkpoint(state, new_posts, cards_seen, details_ok, pages_seen):
    from .store import encode
    return encode({
        "pagination": {
            "page_sequence": state.page_sequence,
            "seen_page_hashes": sorted(state.seen_page_hashes),
            "seen_post_ids": sorted(state.seen_post_ids),
            "seen_cursors": sorted(state.seen_cursors),
            "last_post_id": state.last_post_id,
            "no_change_cycles": state.no_change_cycles,
        },
        "new_posts": new_posts, "cards_seen": cards_seen, "details_ok": details_ok,
        "pages_seen": pages_seen,
    })