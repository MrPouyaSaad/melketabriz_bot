"""Durable, lease-based queue for Divar crawl jobs.

Mirrors the proven analytics queue: atomic slot+task claim, CAS leases that fence
stale workers on SQLite and SKIP LOCKED on PostgreSQL, bounded retries, rate
budget per Divar host, checkpoint/resume and crash recovery. A single job is
never run by two workers at once. No network access happens here.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from urllib.parse import urlsplit

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

from .models import (
    DivarCrawlError, DivarCrawlJob, DivarCrawlPage, DivarPost,
    DivarPostObservation, DivarQueueTask, DivarSourceRate, DivarWorker,
    DivarWorkerSlot, now,
)
from .policy import DEFINITIVE_END_REASONS
from .store import digest, encode


class QueueError(ValueError):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def source_key(search_url):
    return digest(urlsplit(search_url).netloc.casefold())


def enqueue(store, *, submission_key, search_url, query_fingerprint, policy_version,
            parser_version, city_slug="tabriz", category_slug="buy-apartment",
            query_text="", bbox_json=None, max_pages=1, max_posts=0,
            max_runtime_seconds=0, detail_fetch_enabled=False):
    """Create a crawl job and its queue task once per submission_key."""
    if not isinstance(submission_key, str) or not 8 <= len(submission_key) <= 64 \
            or not submission_key.isascii() or not all(c.isalnum() or c in "_-" for c in submission_key):
        raise QueueError("کلید تکرارپذیری ۸ تا ۶۴ نویسه لازم است")
    try:
        with store.session() as db:
            existing = db.scalar(select(DivarCrawlJob).where(DivarCrawlJob.submission_key == submission_key))
            if existing is not None:
                return job_view(existing)
            job = DivarCrawlJob(
                id=uuid4().hex, submission_key=submission_key, search_url=search_url,
                query_fingerprint=query_fingerprint, policy_version=policy_version,
                parser_version=parser_version, city_slug=city_slug, category_slug=category_slug,
                query_text=query_text, bbox_json=bbox_json, max_pages=max_pages,
                max_posts=max_posts, max_runtime_seconds=max_runtime_seconds,
                detail_fetch_enabled=detail_fetch_enabled, status="queued",
            )
            db.add(job)
            db.flush()
            db.add(DivarQueueTask(id=uuid4().hex, job_id=job.id, kind="search_pages",
                                  status="pending", max_attempts=3, available_at=now()))
            db.flush()
            return job_view(job)
    except IntegrityError:
        # Concurrent same-key submission: return the persisted job.
        with store.session() as db:
            existing = db.scalar(select(DivarCrawlJob).where(DivarCrawlJob.submission_key == submission_key))
            if existing is None:
                raise QueueError("ثبت هم‌زمان؛ با همان کلید دوباره تلاش کنید", 409) from None
            return job_view(existing)


def job_view(job):
    return {
        "id": job.id, "submission_key": job.submission_key, "status": job.status,
        "search_url": job.search_url, "query_text": job.query_text,
        "stop_reason": job.stop_reason, "pages_seen": job.pages_seen,
        "cards_seen": job.cards_seen, "new_posts": job.new_posts,
        "details_fetched": job.details_fetched, "errors_count": job.errors_count,
        "created_at": utc(job.created_at).isoformat(),
        "finished_at": utc(job.finished_at).isoformat() if job.finished_at else None,
    }


def claim(store, worker_id):
    """Atomically claim one queued job. Returns None when nothing is due."""
    current = now()
    token = uuid4().hex
    with store.session() as db:
        slot = db.scalar(select(DivarWorkerSlot)
            .where(DivarWorkerSlot.id <= store.limits.slots, DivarWorkerSlot.task_id.is_(None))
            .order_by(DivarWorkerSlot.id).with_for_update(skip_locked=True).limit(1))
        if slot is None:
            return None
        expires = current + timedelta(seconds=store.limits.lease_seconds)
        locked = db.execute(update(DivarWorkerSlot)
            .where(DivarWorkerSlot.id == slot.id, DivarWorkerSlot.task_id.is_(None))
            .values(token=token, expires_at=expires))
        if locked.rowcount != 1:
            return None
        task = db.scalar(select(DivarQueueTask)
            .where(DivarQueueTask.status.in_(["pending", "retry"]),
                   DivarQueueTask.available_at <= current,
                   DivarQueueTask.job_id.in_(
                       select(DivarCrawlJob.id).where(
                           DivarCrawlJob.status.in_(["queued", "running"]))))
            .order_by(DivarQueueTask.available_at, DivarQueueTask.id)
            .with_for_update(skip_locked=True).limit(1))
        if task is None:
            db.execute(update(DivarWorkerSlot)
                .where(DivarWorkerSlot.id == slot.id, DivarWorkerSlot.token == token)
                .values(token=None, expires_at=None))
            return None
        changed = db.execute(update(DivarQueueTask)
            .where(DivarQueueTask.id == task.id, DivarQueueTask.status.in_(["pending", "retry"]))
            .values(status="running", attempts=DivarQueueTask.attempts + 1,
                    lease_token=token, lease_until=expires, started_at=current)
            .execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            db.execute(update(DivarWorkerSlot)
                .where(DivarWorkerSlot.id == slot.id, DivarWorkerSlot.token == token)
                .values(token=None, expires_at=None))
            return None
        db.execute(update(DivarWorkerSlot)
            .where(DivarWorkerSlot.id == slot.id, DivarWorkerSlot.token == token)
            .values(task_id=task.id))
        # Fence the job itself so no second worker resumes it.
        db.execute(update(DivarCrawlJob)
            .where(DivarCrawlJob.id == task.job_id, DivarCrawlJob.status == "queued")
            .values(status="running", lease_token=token, lease_until=expires,
                    started_at=current, updated_at=current)
            .execution_options(synchronize_session=False))
        job = db.get(DivarCrawlJob, task.job_id)
        return {
            "id": task.id, "job_id": job.id, "kind": task.kind, "token": token,
            "attempt": task.attempts + 1, "worker_id": worker_id,
            "search_url": job.search_url, "query_text": job.query_text,
            "max_pages": job.max_pages, "max_posts": job.max_posts,
            "max_runtime_seconds": job.max_runtime_seconds,
            "detail_fetch_enabled": job.detail_fetch_enabled,
            "checkpoint": job.checkpoint_json,
        }


def owned(db, job):
    """Verify the worker still owns the task lease; fence stale workers."""
    task = db.scalar(select(DivarQueueTask)
        .where(DivarQueueTask.id == job["id"], DivarQueueTask.status == "running",
               DivarQueueTask.lease_token == job["token"], DivarQueueTask.lease_until > now())
        .with_for_update())
    if task is None:
        raise QueueError("اجاره اجرای کار منقضی شده است", 409)
    result = db.execute(update(DivarQueueTask)
        .where(DivarQueueTask.id == task.id, DivarQueueTask.lease_token == job["token"],
               DivarQueueTask.status == "running", DivarQueueTask.lease_until > now())
        .values(status="running").execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise QueueError("اجاره کار تغییر کرده است", 409)
    return task


def _release(db, task, *, terminal):
    db.execute(update(DivarWorkerSlot)
        .where(DivarWorkerSlot.task_id == task.id, DivarWorkerSlot.token == task.lease_token)
        .values(task_id=None, token=None, expires_at=None))
    task.lease_token = None
    task.lease_until = None


def checkpoint(store, job, *, pages_seen=None, cards_seen=None, new_posts=None,
               details_fetched=None, state=None):
    """Persist resumable progress with lease fencing. Never loses first_seen."""
    with store.session() as db:
        task = owned(db, job)
        row = db.get(DivarCrawlJob, task.job_id)
        if pages_seen is not None:
            row.pages_seen = pages_seen
        if cards_seen is not None:
            row.cards_seen = cards_seen
        if new_posts is not None:
            row.new_posts = new_posts
        if details_fetched is not None:
            row.details_fetched = details_fetched
        if state is not None:
            row.checkpoint_json = encode(state)
        row.updated_at = now()
        return job_view(row)


def record_page(store, job, *, page_sequence, page_url, cards_count=0,
                new_cards_count=0, parse_status="ok", response_status=None,
                page_hash=None, cursor_fingerprint=None, error_code=None):
    with store.session() as db:
        owned(db, job)
        page = db.scalar(select(DivarCrawlPage)
            .where(DivarCrawlPage.job_id == job["job_id"],
                   DivarCrawlPage.page_sequence == page_sequence))
        if page is None:
            page = DivarCrawlPage(id=uuid4().hex, job_id=job["job_id"],
                                  page_sequence=page_sequence, page_url=page_url)
            db.add(page)
        page.cards_count = cards_count
        page.new_cards_count = new_cards_count
        page.parse_status = parse_status
        page.response_status = response_status
        page.page_hash = page_hash
        page.cursor_fingerprint = cursor_fingerprint
        page.error_code = error_code
        page.fetched_at = now()


def record_error(store, job, *, stage, error_code, http_status=None,
                 post_id=None, message=""):
    with store.session() as db:
        db.add(DivarCrawlError(id=uuid4().hex, job_id=job["job_id"], post_id=post_id,
                               stage=stage[:40], error_code=error_code[:40],
                               http_status=http_status, message_sanitized=(message or "")[:500]))


def upsert_post(store, job, *, source_post_id, canonical_url, parser_version,
                title_raw=None, price_text_raw=None, thumbnail_url=None,
                raw_fields=None, observed_at=None):
    """Deduplicate by source_post_id: keep first_seen, advance last_seen.

    Missing values stay NULL (never zero). A repeat sighting adds an observation
    and refreshes last_seen without creating a duplicate post row.
    """
    seen = observed_at or now()
    with store.session() as db:
        owned(db, job)
        post = db.scalar(select(DivarPost).where(DivarPost.source_post_id == source_post_id))
        created = post is None
        if created:
            post = DivarPost(id=uuid4().hex, source_post_id=source_post_id,
                             canonical_url=canonical_url, parser_version=parser_version,
                             first_seen_at=seen, last_seen_at=seen)
            db.add(post)
            db.flush()
        else:
            post.last_seen_at = seen
            if canonical_url:
                post.canonical_url = canonical_url
        if title_raw is not None:
            post.title_raw = title_raw
        if price_text_raw is not None:
            post.price_text_raw = price_text_raw
        db.add(DivarPostObservation(id=uuid4().hex, post_id=post.id,
                                    source_post_id=source_post_id, observed_at=seen,
                                    price_raw=price_text_raw,
                                    crawl_job_id=job["job_id"]))
        db.flush()
        return {"created": created, "post_id": post.id,
                "first_seen_at": utc(post.first_seen_at).isoformat(),
                "last_seen_at": utc(post.last_seen_at).isoformat()}


def rate_wait(store, job):
    """Seconds to wait before the next request to the same Divar host."""
    current = now()
    key = source_key(job["search_url"])
    with store.session() as db:
        reserved = db.execute(update(DivarSourceRate)
            .where(DivarSourceRate.key == key, DivarSourceRate.next_at <= current)
            .values(next_at=current + timedelta(seconds=store.limits.request_interval)))
        if reserved.rowcount == 1:
            return 0
        row = db.get(DivarSourceRate, key)
        if row is None:
            db.add(DivarSourceRate(key=key, next_at=current + timedelta(seconds=store.limits.request_interval)))
            return 0
        wait = max(.01, (utc(row.next_at) - current).total_seconds())
        # The waiting request consumes the reserved slot too. Otherwise the
        # next request can start immediately when that wait finishes.
        row.next_at = max(utc(row.next_at), current) + timedelta(seconds=store.limits.request_interval)
        return wait


def defer(store, job, seconds):
    """Throttle without consuming a retry attempt (no request was made)."""
    with store.session() as db:
        task = owned(db, job)
        task.status = "retry"
        task.available_at = now() + timedelta(seconds=min(max(seconds, .01), 3600))
        task.attempts -= 1
        _release(db, task, terminal=False)


def complete(store, job, *, stop_reason="END_CONFIRMED"):
    """Mark a job and its task succeeded; release the slot."""
    with store.session() as db:
        task = owned(db, job)
        terminal = stop_reason in DEFINITIVE_END_REASONS
        task.status = "succeeded"
        task.finished_at = now()
        task.duration_ms = max(0, int((now() - utc(task.started_at)).total_seconds() * 1000)) if task.started_at else None
        _release(db, task, terminal=True)
        row = db.get(DivarCrawlJob, task.job_id)
        row.status = "succeeded" if terminal else "incomplete"
        row.stop_reason = stop_reason[:40]
        row.finished_at = now()
        row.lease_token = None
        row.lease_until = None
        row.updated_at = now()
        return job_view(row)


def fail(store, job, code, *, retryable=True, retry_after=0, stop_reason=None):
    with store.session() as db:
        task = owned(db, job)
        terminal = (not retryable) or task.attempts >= task.max_attempts or stop_reason is not None
        task.status = "failed" if terminal else "retry"
        task.error_code = code[:40]
        task.finished_at = now()
        task.duration_ms = max(0, int((now() - utc(task.started_at)).total_seconds() * 1000)) if task.started_at else None
        delay = max(min(2 ** task.attempts, 60), min(max(retry_after, 0), 3600))
        task.available_at = now() + timedelta(seconds=delay)
        if code == "rate_limited":
            key = source_key(job["search_url"])
            db.execute(update(DivarSourceRate)
                .where(DivarSourceRate.key == key, DivarSourceRate.next_at < task.available_at)
                .values(next_at=task.available_at))
        _release(db, task, terminal=terminal)
        row = db.get(DivarCrawlJob, task.job_id)
        row.errors_count += 1
        if terminal:
            row.status = "failed"
            row.stop_reason = (stop_reason or code)[:40]
            row.finished_at = now()
            row.lease_token = None
            row.lease_until = None
        row.updated_at = now()
        return job_view(row)


def cancel(store, job_id, *, stop_reason="CANCELLED"):
    """Admin cancel: terminate the job and fence any running worker."""
    with store.session() as db:
        job = db.get(DivarCrawlJob, job_id)
        if job is None:
            raise QueueError("کار یافت نشد", 404)
        if job.status in {"succeeded", "failed", "cancelled"}:
            return job_view(job)
        tasks = db.scalars(select(DivarQueueTask).where(DivarQueueTask.job_id == job_id)).all()
        for task in tasks:
            if task.status in {"pending", "retry", "running"}:
                db.execute(update(DivarWorkerSlot)
                    .where(DivarWorkerSlot.task_id == task.id)
                    .values(task_id=None, token=None, expires_at=None))
                task.status = "cancelled"
                task.finished_at = now()
                task.lease_token = None
                task.lease_until = None
        job.status = "cancelled"
        job.stop_reason = stop_reason[:40]
        job.finished_at = now()
        job.lease_token = None
        job.lease_until = None
        job.updated_at = now()
        return job_view(job)


def recover(store, limit=20):
    """Recover jobs whose worker died: expired leases go back to retry."""
    recovered = 0
    with store.session() as db:
        rows = db.scalars(select(DivarQueueTask)
            .where(DivarQueueTask.status == "running", DivarQueueTask.lease_until <= now())
            .order_by(DivarQueueTask.lease_until)
            .with_for_update(skip_locked=True).limit(min(limit, 100))).all()
        for task in rows:
            result = db.execute(update(DivarQueueTask)
                .where(DivarQueueTask.id == task.id, DivarQueueTask.status == "running",
                       DivarQueueTask.lease_token == task.lease_token,
                       DivarQueueTask.lease_until <= now())
                .values(error_code="worker_crash").execution_options(synchronize_session=False))
            if result.rowcount != 1:
                continue
            terminal = task.attempts >= task.max_attempts
            task.status = "failed" if terminal else "retry"
            task.error_code = "worker_crash"
            task.available_at = now() + timedelta(seconds=min(2 ** task.attempts, 60))
            task.finished_at = now()
            _release(db, task, terminal=terminal)
            job = db.get(DivarCrawlJob, task.job_id)
            if job is not None and job.status == "running":
                job.lease_token = None
                job.lease_until = None
                if terminal:
                    job.status = "failed"
                    job.stop_reason = "worker_crash"
                    job.finished_at = now()
                else:
                    job.status = "queued"
                job.updated_at = now()
            db.add(DivarCrawlError(id=uuid4().hex, job_id=task.job_id, stage="worker",
                                   error_code="worker_crash"))
            recovered += 1
    return recovered


def heartbeat(store, worker_id, state, active):
    with store.session() as db:
        worker = db.get(DivarWorker, worker_id)
        if worker is None:
            db.add(DivarWorker(id=worker_id, state=state, active_tasks=active))
        else:
            worker.heartbeat_at = now()
            worker.state = state
            worker.active_tasks = active


def health(store):
    with store.session() as db:
        outstanding = db.scalar(select(func.count()).select_from(DivarQueueTask)
                                .where(DivarQueueTask.status.in_(["pending", "running", "retry"]))) or 0
        online = db.scalar(select(func.count()).select_from(DivarWorker)
                           .where(DivarWorker.heartbeat_at > now() - timedelta(seconds=60))) or 0
        return {"outstanding": outstanding, "workers_online": online}
