"""Explicit superadmin diagnostics, never polled by bot or Reporter."""
from datetime import timedelta

from sqlalchemy import func, select

from .models import Budget, Snapshot, Task, TaskEvent, WorkerState, now
from .queue import utc


def health(store):
    with store.session() as db:
        counts=dict(db.execute(select(Task.status,func.count()).group_by(Task.status)).all())
        budget=db.get(Budget,1)
        recent=now()-timedelta(days=1)
        errors=dict(db.execute(select(TaskEvent.code,func.count()).where(TaskEvent.created_at>=recent,TaskEvent.code!="succeeded").group_by(TaskEvent.code)).all())
        worker_rows=db.scalars(select(WorkerState).where(WorkerState.heartbeat_at>now()-timedelta(minutes=5)).limit(20)).all()
        workers=[{"id":w.id,"state":w.state if utc(w.heartbeat_at)>now()-timedelta(seconds=60) else "stale",
                  "heartbeat_at":utc(w.heartbeat_at).isoformat(),"active_tasks":w.active_tasks} for w in worker_rows]
        earliest=db.scalar(select(func.min(Task.created_at)).where(Task.status.in_(["pending","retry"])))
        last=db.scalar(select(func.max(Snapshot.ingested_at)))
        return {"workers":workers,"worker_online":any(w["state"] in {"idle","running"} for w in workers),
            "tasks":counts,"outstanding":budget.outstanding if budget else None,"capacity":budget.capacity if budget else None,
            "queue_lag_seconds":max(0,(now()-utc(earliest)).total_seconds()) if earliest else 0,
            "last_successful_ingestion":utc(last).isoformat() if last else None,"errors_last_24h":errors,
            "average_duration_ms":float(db.scalar(select(func.avg(TaskEvent.duration_ms)).where(TaskEvent.created_at>=recent)) or 0),
            "snapshots":db.scalar(select(func.count()).select_from(Snapshot)) or 0,
            "average_coverage":str(db.scalar(select(func.avg(Snapshot.coverage))) or 0),
            "pool_budget":{"size":1,"max_overflow":0},"notice":"آمار داخلی زیرساخت؛ بدون پیش‌بینی یا قیمت‌گذاری"}
