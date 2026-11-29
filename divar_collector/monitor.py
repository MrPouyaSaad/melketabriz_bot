"""RunMonitor: per-job metrics and safe operational logging.

Reads job/page/error rows from the Phase A tables and emits structured logs via
the existing Advisor24 logging subsystem (core.app_logging). No private or
personal data is logged; values are redacted by that subsystem.
"""
from __future__ import annotations

from sqlalchemy import func, select

from .models import (
    DivarCrawlError, DivarCrawlJob, DivarCrawlPage, DivarPost,
    DivarPostObservation, now,
)
from .service import persisted_to_state


def _log():
    # Imported lazily so importing the collector never requires the web app.
    from core.app_logging import record_log
    return record_log


def job_metrics(store, job_id):
    """Return a metrics snapshot for one job (no sensitive data)."""
    with store.session() as db:
        job = db.get(DivarCrawlJob, job_id)
        if job is None:
            return None
        pages = db.scalar(select(func.count()).select_from(DivarCrawlPage)
                          .where(DivarCrawlPage.job_id == job_id)) or 0
        errors = db.scalar(select(func.count()).select_from(DivarCrawlError)
                           .where(DivarCrawlError.job_id == job_id)) or 0
        observations = db.scalar(select(func.count()).select_from(DivarPostObservation)
                                 .where(DivarPostObservation.crawl_job_id == job_id)) or 0
        return {
            "job_id": job.id,
            "state": persisted_to_state(job.status, job.stop_reason),
            "pages_seen": job.pages_seen,
            "pages_recorded": pages,
            "cards_seen": job.cards_seen,
            "new_posts": job.new_posts,
            "duplicates": max(observations - job.new_posts, 0),
            "details_fetched": job.details_fetched,
            "price_changes": observations,
            "errors_count": errors,
            "stop_reason": job.stop_reason,
            "has_checkpoint": bool(job.checkpoint_json),
            "started_at": now().isoformat() if job.started_at else None,
            "finished_at": now().isoformat() if job.finished_at else None,
        }


def log_event(event, *, job_id=None, **fields):
    """Emit a structured, redacted operational log line for the collector."""
    record_log = _log()
    safe = {key: value for key, value in fields.items()
            if key in {"pages", "cards", "new_posts", "duplicates", "details_ok",
                       "details_failed", "price_changes", "errors", "state",
                       "stop_reason", "error_code", "http_status", "duration_ms"}}
    record_log(level="INFO", category="divar.collector", component="divar_worker",
               message=f"divar.{event}", technical_detail=str(safe), queued=True)


def worker_online(store, within_seconds=60):
    from .models import DivarWorker
    from datetime import timedelta
    with store.session() as db:
        count = db.scalar(select(func.count()).select_from(DivarWorker)
                          .where(DivarWorker.heartbeat_at > now() - timedelta(seconds=within_seconds))) or 0
        return count