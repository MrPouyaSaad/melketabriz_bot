"""SearchJobService: create and manage crawl jobs with a controlled state machine.

Rich lifecycle states are mapped onto the queue's persisted status strings so the
Phase A queue and tests stay compatible. A paused/stopped job is never restarted
from the beginning: it resumes from its last valid checkpoint. No network access
happens here; the worker performs all fetching.
"""
from __future__ import annotations

from sqlalchemy import select

from . import queue
from .models import DivarCrawlJob, now
from .policy import POLICY_VERSION
from .selectors import PARSER_VERSION
from .store import digest
from .url_builder import build_search_url, url_fingerprint

# Rich lifecycle states (persisted via a mapping to queue status strings).
PENDING = "PENDING"
RUNNING = "RUNNING"
PAUSED = "PAUSED"
CANCELLING = "CANCELLING"
CANCELLED = "CANCELLED"
COMPLETED = "COMPLETED"
COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"
FAILED = "FAILED"
BLOCKED_BY_SOURCE = "BLOCKED_BY_SOURCE"

# Persisted queue status for each rich state.
_STATUS_MAP = {
    PENDING: "queued",
    RUNNING: "running",
    PAUSED: "paused",
    CANCELLING: "cancelling",
    CANCELLED: "cancelled",
    COMPLETED: "succeeded",
    COMPLETED_WITH_ERRORS: "incomplete",
    FAILED: "failed",
    BLOCKED_BY_SOURCE: "failed",
}

# Allowed transitions; anything else is rejected as invalid.
_TRANSITIONS = {
    PENDING: {RUNNING, PAUSED, CANCELLING, CANCELLED},
    RUNNING: {PAUSED, CANCELLING, CANCELLED, COMPLETED, COMPLETED_WITH_ERRORS, FAILED, BLOCKED_BY_SOURCE},
    PAUSED: {RUNNING, CANCELLING, CANCELLED},
    CANCELLING: {CANCELLED},
    CANCELLED: set(),
    COMPLETED: set(),
    COMPLETED_WITH_ERRORS: set(),
    FAILED: set(),
    BLOCKED_BY_SOURCE: set(),
}

_TERMINAL = {CANCELLED, COMPLETED, COMPLETED_WITH_ERRORS, FAILED, BLOCKED_BY_SOURCE}


class ServiceError(ValueError):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def persisted_to_state(status, stop_reason=None):
    if status == "queued":
        return PENDING
    if status == "running":
        return RUNNING
    if status == "paused":
        return PAUSED
    if status == "cancelling":
        return CANCELLING
    if status == "cancelled":
        return CANCELLED
    if status == "succeeded":
        return COMPLETED
    if status == "incomplete":
        return COMPLETED_WITH_ERRORS
    if status == "failed":
        return BLOCKED_BY_SOURCE if stop_reason == "BLOCKED_BY_SOURCE" else FAILED
    return PENDING


def state_to_persisted(state):
    if state not in _STATUS_MAP:
        raise ServiceError("وضعیت نامعتبر است")
    return _STATUS_MAP[state]


def can_transition(current, target):
    return target in _TRANSITIONS.get(current, set())


def create_job(store, *, submission_key, city="tabriz", category="buy-apartment",
               query_text="", deal=None, min_area=None, max_area=None, min_price=None,
               max_price=None, rooms=None, build_year=None, bbox=None, map_bbox=None,
               max_pages=1, max_posts=0, max_runtime_seconds=0, detail_fetch_enabled=False):
    """Build a public search URL and enqueue a job once per submission_key."""
    url = build_search_url(city=city, category=category, query_text=query_text,
                           deal=deal, min_area=min_area, max_area=max_area,
                           min_price=min_price, max_price=max_price, rooms=rooms,
                           build_year=build_year, bbox=bbox, map_bbox=map_bbox)
    return queue.enqueue(store, submission_key=submission_key, search_url=url,
                         query_fingerprint=url_fingerprint(url),
                         policy_version=POLICY_VERSION, parser_version=PARSER_VERSION,
                         city_slug=city, category_slug=category, query_text=query_text,
                         max_pages=max_pages, max_posts=max_posts,
                         max_runtime_seconds=max_runtime_seconds,
                         detail_fetch_enabled=detail_fetch_enabled)


def get_job(store, job_id):
    with store.session() as db:
        job = db.get(DivarCrawlJob, job_id)
        if job is None:
            raise ServiceError("کار یافت نشد", 404)
        return _view(job)


def list_jobs(store, *, status=None, limit=50):
    with store.session() as db:
        query = select(DivarCrawlJob).order_by(DivarCrawlJob.created_at.desc()).limit(limit)
        if status:
            query = select(DivarCrawlJob).where(DivarCrawlJob.status == status).order_by(
                DivarCrawlJob.created_at.desc()).limit(limit)
        return [_view(job) for job in db.scalars(query).all()]


def _view(job):
    state = persisted_to_state(job.status, job.stop_reason)
    return {
        "id": job.id, "state": state, "status": job.status,
        "search_url": job.search_url, "query_text": job.query_text,
        "stop_reason": job.stop_reason, "pages_seen": job.pages_seen,
        "cards_seen": job.cards_seen, "new_posts": job.new_posts,
        "details_fetched": job.details_fetched, "errors_count": job.errors_count,
        "has_checkpoint": bool(job.checkpoint_json),
        "created_at": queue.utc(job.created_at).isoformat(),
        "finished_at": queue.utc(job.finished_at).isoformat() if job.finished_at else None,
    }


def _transition(store, job_id, target, *, stop_reason=None):
    with store.session() as db:
        job = db.get(DivarCrawlJob, job_id)
        if job is None:
            raise ServiceError("کار یافت نشد", 404)
        current = persisted_to_state(job.status, job.stop_reason)
        if current == target:
            return _view(job)
        if not can_transition(current, target):
            raise ServiceError(f"گذار نامعتبر: {current} → {target}", 409)
        job.status = state_to_persisted(target)
        if stop_reason:
            job.stop_reason = stop_reason[:40]
        if target in _TERMINAL:
            job.finished_at = now()
            job.lease_token = None
            job.lease_until = None
        job.updated_at = now()
        return _view(job)


def pause_job(store, job_id):
    """Pause a pending/running job; it will not be claimed until resumed."""
    return _manual_pause(store, job_id)


def _manual_pause(store, job_id):
    with store.session() as db:
        job = db.get(DivarCrawlJob, job_id)
        if job is None:
            raise ServiceError("کار یافت نشد", 404)
        current = persisted_to_state(job.status, job.stop_reason)
        if current not in {PENDING, RUNNING}:
            raise ServiceError(f"توقف ممکن نیست از وضعیت {current}", 409)
        # Release any running task so the worker stops at its next checkpoint.
        for task in db.scalars(select(queue.DivarQueueTask).where(
                queue.DivarQueueTask.job_id == job_id,
                queue.DivarQueueTask.status.in_(["running", "pending", "retry"]))).all():
            db.execute(queue.update(queue.DivarWorkerSlot)
                       .where(queue.DivarWorkerSlot.task_id == task.id)
                       .values(task_id=None, token=None, expires_at=None))
            task.status = "paused"
            task.lease_token = None
            task.lease_until = None
        job.status = "paused"
        job.lease_token = None
        job.lease_until = None
        job.updated_at = now()
        return _view(job)


def resume_job(store, job_id):
    """Resume a paused job from its last valid checkpoint (never from scratch)."""
    with store.session() as db:
        job = db.get(DivarCrawlJob, job_id)
        if job is None:
            raise ServiceError("کار یافت نشد", 404)
        current = persisted_to_state(job.status, job.stop_reason)
        if current != PAUSED:
            raise ServiceError(f"ادامه فقط از وضعیت PAUSED ممکن است، نه {current}", 409)
        job.status = "queued"
        job.updated_at = now()
        for task in db.scalars(select(queue.DivarQueueTask).where(
                queue.DivarQueueTask.job_id == job_id,
                queue.DivarQueueTask.status == "paused")).all():
            task.status = "pending"
            task.available_at = now()
        return _view(job)


def cancel_job(store, job_id):
    """Cancel a job (fences any running worker via the queue)."""
    with store.session() as db:
        job = db.get(DivarCrawlJob, job_id)
        if job is None:
            raise ServiceError("کار یافت نشد", 404)
        current = persisted_to_state(job.status, job.stop_reason)
        if current in _TERMINAL:
            return _view(job)
    queue.cancel(store, job_id)
    return get_job(store, job_id)