"""Independent optional entrypoint. NEVER started by bot/runtime/publishing."""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys


def main():
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"): stream.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser(description="پردازشگر مستقل زیرساخت تحلیل")
    parser.add_argument("--once",action="store_true")
    parser.add_argument("--mock",help="فایل پاسخ‌های ساختگی؛ بدون تماس با API")
    args=parser.parse_args()
    from intelligence.store import Limits, Store, digest
    from intelligence.source import source_config
    from intelligence.worker import Worker
    from core.settings import DATABASE_URL
    from core.property_sources import read_source_config, source_config_path
    from core.models import Tenant
    from sqlalchemy import create_engine, select

    limits=Limits(deadline_seconds=float(os.getenv("ANALYTICS_TASK_DEADLINE","20")),
                  lease_seconds=float(os.getenv("ANALYTICS_LEASE_SECONDS","35")),
                  request_interval=float(os.getenv("ANALYTICS_REQUEST_INTERVAL","1")))
    store=Store(os.getenv("ANALYTICS_DATABASE_URL",DATABASE_URL),limits)
    # Tiny separate authorization pool; never borrows runtime SessionLocal.
    auth=create_engine(DATABASE_URL,pool_size=1,max_overflow=0,pool_timeout=2,pool_pre_ping=True,
                       connect_args={"check_same_thread":False,"timeout":2} if DATABASE_URL.startswith("sqlite") else
                                    {"connect_timeout":3,"options":"-c statement_timeout=3000"})
    def guard(job):
        with auth.connect() as connection:
            tenant=connection.execute(select(Tenant.bot_id,Tenant.bot_type).where(Tenant.id==job["tenant_id"])).first()
        return bool(tenant and tenant.bot_id==job["bot_id"] and tenant.bot_type=="advisor" and
                    digest(source_config(read_source_config(source_config_path(tenant.bot_id))))==job["source_fingerprint"])
    fixtures=None
    if args.mock:
        from pathlib import Path
        target=Path(args.mock)
        if target.stat().st_size>1048576: raise ValueError("فایل ساختگی بیش از حد بزرگ است")
        fixtures=json.loads(target.read_text(encoding="utf8"))
    worker=Worker(store,guard=guard,fixtures=fixtures)
    for name in (signal.SIGINT,signal.SIGTERM): signal.signal(name,lambda *_:worker.stop.set())
    try:
        if args.once: worker.once()
        else: worker.run()
    finally:
        from intelligence.queue import heartbeat
        from sqlalchemy.exc import SQLAlchemyError
        try: heartbeat(store,worker.id,"stopped",0)
        except SQLAlchemyError: pass
        store.close(); auth.dispose()


if __name__=="__main__":
    main()
