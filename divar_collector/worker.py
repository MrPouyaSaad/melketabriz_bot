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

from sqlalchemy import func, select

from . import detail_fetcher, detail_parser, fetcher, normalizer, pagination, policy, queue, repository, result_parser
from .models import DivarPost, DivarPostObservation, now
from .selectors import PARSER_VERSION


class _SourceBlocked(Exception):
    """A detail response restricted the source; terminate the whole job."""


@dataclass
class RunLimits:
    max_pages: int = 30
    max_posts: int = 500
    max_runtime_seconds: float = 600
    max_detail_concurrency: int = 1
    detail_timeout: int = 15
    max_browser_navigations: int | None = None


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
            if not policy.live_fetch_enabled():
                raise fetcher.FetchError("live_fetch_disabled", retryable=False)
            if policy.browser_renderer_enabled():
                from .browser_renderer import BrowserRenderer, render_public_page
                if self._browser_session is None:
                    self._browser_session = BrowserRenderer(
                        max_pages=self._browser_max_pages, sample_limit=self._browser_max_posts,
                        stop=self.stop, resume=self._browser_resume, deadline=self._browser_deadline,
                        max_navigations=self.limits.max_browser_navigations)
                    self._browser_session.__enter__()
                return render_public_page(url, throttle=throttle, session=self._browser_session)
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
        self._browser_session = None
        try:
            if not self._allowed(job):
                # Policy/flag off: stop safely without fetching.
                queue.fail(self.store, job, "policy_disabled", retryable=False,
                           stop_reason="BLOCKED_BY_SOURCE")
                self.log("policy_disabled", job_id=job["job_id"])
                return True
            self._run_job(job, started)
        except _SourceBlocked:
            queue.fail(self.store, job, "BLOCKED_BY_SOURCE", retryable=False,
                       stop_reason="BLOCKED_BY_SOURCE")
            self.log("blocked_by_source", job_id=job["job_id"], stage="detail")
        except queue.QueueError as exc:
            # Lease lost (cancel/pause/recovery) — never force a restart.
            self.log("job_fenced", job_id=job.get("job_id"), error_code=str(exc))
        except fetcher.FetchError as exc:
            queue.record_error(self.store, job, stage="fetch", error_code=exc.code,
                               http_status=exc.http_status)
            queue.fail(self.store, job, exc.code, retryable=exc.retryable,
                       stop_reason="CURSOR_INVALID" if exc.code == "browser_cursor_invalid" else
                       (None if exc.retryable else "NETWORK_ERROR"))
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
            if self._browser_session is not None:
                self._browser_session.__exit__(None, None, None)
            queue.heartbeat(self.store, self.id, "idle", 0)
        self.log("job_cycle_done", job_id=job.get("job_id"),
                 duration_ms=int((time.monotonic() - started) * 1000))
        return True

    def _run_job(self, job, started):
        max_pages = min(job["max_pages"] or self.limits.max_pages, self.limits.max_pages)
        max_posts = min(job["max_posts"] or self.limits.max_posts, self.limits.max_posts,
                        self.store.limits.max_posts_per_job)
        deadline = started + min(job["max_runtime_seconds"] or self.limits.max_runtime_seconds,
                                 self.limits.max_runtime_seconds)

        checkpoint = _load_checkpoint(job.get("checkpoint"))
        state = checkpoint["pagination"]
        card_cache = result_parser.CardCache(entries=checkpoint.get('card_cache') or {})
        committed_card_cache = dict(card_cache.entries)
        self._browser_resume = checkpoint.get("browser")
        self._browser_max_pages = max_pages
        self._browser_max_posts = max_posts
        self._browser_deadline = deadline
        do_fetch = self._fetcher()

        url = checkpoint.get("next_url") or job["search_url"]
        pages_this_run = 0
        new_posts_total = checkpoint["new_posts"]
        # A repository transaction may commit immediately before a crash,
        # while the page checkpoint still has the preceding counter. The first
        # observation and first_seen share the creation timestamp atomically.
        with self.store.session() as db:
            durable_ids = set(db.scalars(select(DivarPost.source_post_id)
                .join(DivarPostObservation, DivarPostObservation.post_id == DivarPost.id)
                .where(DivarPostObservation.crawl_job_id == job['job_id']).distinct()))
            committed = db.scalar(select(func.count(func.distinct(DivarPost.id)))
                .join(DivarPostObservation, DivarPostObservation.post_id == DivarPost.id)
                .where(DivarPostObservation.crawl_job_id == job["job_id"],
                       DivarPostObservation.observed_at == DivarPost.first_seen_at))
        new_posts_total = max(new_posts_total, committed)
        recovered_ids = durable_ids != state.seen_post_ids
        recovering_page = recovered_ids
        state.seen_post_ids = durable_ids
        committed_card_cache = card_cache.snapshot(durable_ids)
        cache_sanitized = committed_card_cache != card_cache.entries
        card_cache.entries = dict(committed_card_cache)
        if new_posts_total != checkpoint["new_posts"] or recovered_ids or cache_sanitized:
            recovered_state = _dump_checkpoint(state, new_posts_total, checkpoint['cards_seen'],
                checkpoint['details_ok'], checkpoint['pages_seen'], next_url=checkpoint.get('next_url'))
            recovered_state.update(pending_page=checkpoint.get('pending_page', False),
                browser=checkpoint.get('browser'), card_cache=committed_card_cache)
            queue.checkpoint(self.store, job, new_posts=new_posts_total, state=recovered_state)
        cards_total = checkpoint["cards_seen"]
        details_ok = checkpoint["details_ok"]
        stop_reason = pagination.POSSIBLE_END_UNCONFIRMED

        pending_page = checkpoint.get("pending_page", False)
        while pending_page or checkpoint["pages_seen"] + pages_this_run < max_pages:
            if self.stop.is_set():
                stop_reason = "CANCELLED"
                break
            if time.monotonic() > deadline:
                stop_reason = "SAFETY_LIMIT_REACHED"
                break
            if new_posts_total >= max_posts:
                stop_reason = "SAFETY_LIMIT_REACHED"
                break

            throttle = lambda: queue.rate_wait(self.store, job)
            result = do_fetch(url, throttle)

            if getattr(result, "blocked", False):
                # CAPTCHA / access restriction: stop before parsing, pagination or
                # completion. Never retry, never advance the checkpoint, never
                # claim a successful (or empty) extraction.
                reason = policy.challenge_marker(getattr(result, "body", "")) or result.block_code
                content_type = getattr(result, "content_type", "") or ""
                queue.record_error(self.store, job, stage="fetch",
                                   error_code=result.block_code,
                                   http_status=result.status_code,
                                   message=f"blocked reason={reason} status={result.status_code} "
                                           f"content_type={content_type} url={url}")
                queue.fail(self.store, job, "BLOCKED_BY_SOURCE", retryable=False,
                           stop_reason="BLOCKED_BY_SOURCE")
                self.log("blocked_by_source", job_id=job["job_id"],
                         http_status=result.status_code, block_code=result.block_code,
                         reason=reason, content_type=content_type, url=url)
                return

            cards, skipped = result_parser.parse_cards(result.body, cache=card_cache)
            if result_parser.schema_anomaly(cards, document=result.body):
                queue.record_error(self.store, job, stage="parse", error_code="PARSER_SCHEMA_CHANGED")
                queue.fail(self.store, job, "PARSER_SCHEMA_CHANGED", retryable=False,
                           stop_reason="PARSER_SCHEMA_CHANGED")
                self.log("schema_changed", job_id=job["job_id"])
                return

            # Keep one observation per id per page. Do not mark unpersisted
            # cards seen: the post budget can stop in the middle of this DOM.
            unique = list({card.post_id: card for card in cards}.values())
            # Successful detail saves are durable, including across checkpoint
            # recovery. Overlapping virtual DOM windows must not refetch them.
            detailed_ids = set()
            if job["detail_fetch_enabled"]:
                with self.store.session() as db:
                    detailed_ids = set(db.scalars(select(DivarPost.source_post_id).where(
                        DivarPost.source_post_id.in_([card.post_id for card in unique]),
                        DivarPost.detail_status == "available")))
            fresh = [card for card in unique if card.post_id not in state.seen_post_ids]
            page_hash = pagination.page_hash(cards)
            repeated = page_hash in state.seen_page_hashes and not pending_page
            if not pending_page:
                pages_this_run += 1
                cards_total += len(cards)

            new_this_page = 0
            partial = False
            unchanged = [dict(source_post_id=card.post_id, price_text_raw=card.price_text_raw,
                              price_normalized=(committed_card_cache.get(card.post_id) or {}).get('normalized_price'))
                         for card in unique if card.post_id in state.seen_post_ids
                         and card.post_id not in card_cache.changed_ids]
            observed = repository.record_card_observations(self.store, job, observations=unchanged) if (
                unchanged and time.monotonic() < deadline and not self.stop.is_set()) else {}
            for card in unique:
                if time.monotonic() >= deadline or self.stop.is_set():
                    stop_reason = "SAFETY_LIMIT_REACHED"
                    partial = True
                    break
                if new_posts_total >= max_posts and card.post_id not in state.seen_post_ids:
                    stop_reason = "SAFETY_LIMIT_REACHED"
                    partial = True
                    break
                saved = None
                cached = committed_card_cache.get(card.post_id) or {}
                if card.post_id in state.seen_post_ids and card.post_id not in card_cache.changed_ids:
                    saved = observed.get(card.post_id)
                if saved is None:
                    fields = normalizer.card_fields(card)
                    saved = repository.save_discovered_post(
                        self.store, job, source_post_id=card.post_id,
                        canonical_url=card.url, parser_version=PARSER_VERSION,
                        title_raw=card.title_raw, price_text_raw=card.price_text_raw,
                        fields=fields, card_only=True)
                    cached = dict(normalized_price=str(fields['price_amount']) if fields.get('price_amount') is not None else None)
                if saved.get("limit_reached"):
                    stop_reason = "SAFETY_LIMIT_REACHED"
                    partial = True
                    break
                state.seen_post_ids.add(card.post_id)
                if card.post_id in card_cache.entries:
                    committed_card_cache[card.post_id] = dict(card_cache.entries[card.post_id],
                        normalized_price=cached.get('normalized_price'))
                else:
                    committed_card_cache.pop(card.post_id, None)
                if saved["created"]:
                    new_posts_total += 1
                    new_this_page += 1
                if job["detail_fetch_enabled"] and card.post_id not in detailed_ids:
                    ok = self._fetch_detail(job, card, deadline)
                    if not ok:
                        queue.fail(self.store, job, "detail_error", retryable=False)
                        return
                    details_ok += 1 if ok else 0

            queue.record_page(self.store, job, page_sequence=checkpoint["pages_seen"] + pages_this_run,
                              page_url=url, cards_count=len(cards),
                              new_cards_count=new_this_page,
                              response_status=result.status_code,
                              page_hash=page_hash)
            next_href = pagination.next_page_link(result.body)
            browser_action = getattr(result, "continuation", None)
            if pending_page:
                state.page_sequence = max(0, state.page_sequence - 1)
            cursors_before_page = state.seen_cursors.copy()
            status = pagination.advance(state, cards, next_href=next_href,
                                        has_load_more=bool(pagination.load_more_control(result.body)) or
                                        browser_action in {pagination.LOAD_MORE, "SCROLL"},
                                        max_cycles=self.limits.max_pages,
                                        fresh_cards=fresh or (unique if recovering_page else []))
            if partial:
                # An observed next link is not consumed until this page has
                # finished. Resume must be allowed to follow it exactly once.
                state.seen_cursors = cursors_before_page
            if getattr(result, 'continuation_evidence', {}).get('stop_reason') == 'no_new_ids':
                status = pagination.POSSIBLE_END_UNCONFIRMED
            browser_checkpoint = getattr(result, "browser_checkpoint", None)
            next_url = _absolute(next_href, url) if status == pagination.NEXT_URL else None
            if partial or browser_action in {pagination.LOAD_MORE, "SCROLL"}:
                next_url = url
            if browser_checkpoint:
                browser_checkpoint = dict(browser_checkpoint, pending_page=partial)
            saved_state = _dump_checkpoint(state, new_posts_total, cards_total,
                details_ok, checkpoint["pages_seen"] + pages_this_run, next_url=next_url)
            saved_state.update(pending_page=partial, browser=browser_checkpoint,
                               card_cache=result_parser.CardCache(entries=committed_card_cache).snapshot(state.seen_post_ids),
                               incremental=card_cache.stats)
            queue.checkpoint(self.store, job, pages_seen=checkpoint["pages_seen"] + pages_this_run,
                             cards_seen=cards_total, new_posts=new_posts_total,
                             details_fetched=details_ok,
                             state=saved_state)
            pending_page = False
            if partial or new_posts_total >= max_posts or (
                    checkpoint["pages_seen"] + pages_this_run >= max_pages and
                    status in {pagination.NEXT_URL, pagination.LOAD_MORE}):
                stop_reason = "SAFETY_LIMIT_REACHED"
                break
            resume_replay = recovering_page
            recovering_page = False
            if (repeated or not fresh) and not resume_replay:
                stop_reason = status if status in {pagination.NO_NEXT_PAGE, pagination.END_CONFIRMED} else "POSSIBLE_END_UNCONFIRMED"
                break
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
                if browser_action not in {pagination.LOAD_MORE, "SCROLL"}:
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
                raise _SourceBlocked()
            detail = detail_parser.parse_detail(result.body, post_id=card.post_id)
            if not detail.title_raw or not (detail.rows or detail.description_raw):
                raise fetcher.FetchError("detail_content_missing", retryable=False,
                                         http_status=result.status_code)
            fields = detail_parser.detail_to_fields(detail)
            repository.save_discovered_post(
                self.store, job, source_post_id=card.post_id, canonical_url=card.url,
                parser_version=PARSER_VERSION, fields=fields)
            return True
        except fetcher.FetchError as exc:
            queue.record_error(self.store, job, stage="detail", post_id=card.post_id,
                               error_code=exc.code, http_status=exc.http_status)
            return False
        except (queue.QueueError, _SourceBlocked):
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
    from urllib.parse import urljoin
    return urljoin(base, href)


def _load_checkpoint(raw):
    if not raw:
        return {"pagination": pagination.PageState(), "new_posts": 0,
                "cards_seen": 0, "details_ok": 0, "pages_seen": 0}
    import json
    try:
        data = json.loads(raw)
        # Older workers encoded the state before queue.checkpoint encoded it.
        if isinstance(data, str):
            data = json.loads(data)
    except (ValueError, TypeError):
        data = {}
    if not isinstance(data, dict):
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
            "pages_seen": data.get("pages_seen", 0), "next_url": data.get("next_url"),
            "pending_page": data.get("pending_page", False), "browser": data.get("browser"),
            "card_cache": data.get("card_cache") if isinstance(data.get("card_cache"), dict) else {}}


def _dump_checkpoint(state, new_posts, cards_seen, details_ok, pages_seen, *, next_url=None):
    return {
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
        "next_url": next_url,
    }
