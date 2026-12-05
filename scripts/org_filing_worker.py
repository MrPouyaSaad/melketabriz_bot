"""Staging-only autonomous Filing worker for synthetic Dot Console missions."""
import logging
import os
import re
import time

from fastapi import HTTPException
from sqlalchemy import select

from apps.web import dot_console, org_core_routes as missions
from core.db import engine, session_scope
from core.models import AdminAudit
from core.org_core import FilingBrief, Mission, MissionContract, MissionEvent, ORG_ID, Role
from core.runtime_guards import LifetimeLock


ROLE = Role.FILING_MANAGER
CLAIM = "staging-filing-agent/v1"
LOG = logging.getLogger(__name__)


def staging_target():
    mission_id = os.getenv("ADVISOR24_FILING_AGENT_MISSION_ID", "")
    if (os.getenv("ADVISOR24_STAGING_FILING_AGENT") != "1"
            or os.getenv("BOT_ENVIRONMENT") != "staging"
            or os.getenv("DATABASE_URL")
            != "postgresql+psycopg://advisor24_staging@127.0.0.1:55432/advisor24_staging"
            or os.getenv("PGPASSFILE") != "/etc/advisor24-staging/app.pgpass"
            or not re.fullmatch(r"[a-f0-9]{32}", mission_id)):
        raise SystemExit("Filing Agent requires explicit Staging configuration and a synthetic mission ID")
    return mission_id


def eligible(mission_id):
    with session_scope() as db:
        result = db.execute(select(Mission, FilingBrief, MissionContract)
                            .join(FilingBrief, FilingBrief.mission_id == Mission.id)
                            .join(MissionContract, MissionContract.mission_id == Mission.id)
                            .where(Mission.id == mission_id, Mission.organization_id == ORG_ID,
                                   Mission.assignee == ROLE, MissionContract.actor == Role.CEO,
                                   Mission.status.in_(("queued", "changes_requested", "running")))).one_or_none()
        if result is None:
            return None
        row, brief, contract = result
        codes = brief.details.get("codes", [])
        if (not contract.request_key.startswith(dot_console.PREFIX)
                or not codes or not set(codes) <= dot_console.FIXTURES.keys()):
            return None
        event = db.scalar(select(MissionEvent).where(MissionEvent.mission_id == row.id,
                                                     MissionEvent.revision == row.revision))
        if row.status == "running" and (event is None or event.actor != ROLE or event.report != CLAIM):
            return None
        # If resuming a claimed revision, the prior event is the CEO's input.
        if row.status == "running":
            event = db.scalar(select(MissionEvent).where(MissionEvent.mission_id == row.id,
                                                         MissionEvent.revision == row.revision - 1))
        feedback = event.report if event and event.status == "changes_requested" and event.actor == Role.CEO else None
        return row.status, row.revision, codes, feedback


def audit(mission_id, action, revision):
    with session_scope() as db:
        db.add(AdminAudit(action=f"filing_agent.{action}", target=mission_id, detail=f"revision={revision}"))


def process(mission_id):
    lock = LifetimeLock(engine, f"advisor24:staging-filing:{mission_id}")
    if not lock.acquire():
        return None
    revision = None
    try:
        work = eligible(mission_id)
        if not work:
            return None
        status, revision, codes, feedback = work
        if status != "running":
            started = missions.record_progress(mission_id, missions.Progress(
                status="running", revision=revision, report=CLAIM), ROLE)
            revision = started["revision"]
        audit(mission_id, "claimed" if status != "running" else "resumed", revision)
        observations = {code: dot_console.fixture(code) for code in codes}
        summary = "; ".join(
            f"{code}: area={item['specifications']['area']}, price={item['specifications']['price']}, "
            f"published={item['specifications']['is_published']}"
            for code, item in observations.items()
        )
        # The source supplies listing facts, not independent confirmations of
        # legal status, valuation, booking readiness, or seller intent.
        gaps = f"Synthetic fixture observations: {summary}. No independent evidence for filing criteria."
        advice = "Keep these files in needs_review; verify unresolved criteria before recommending."
        if feedback:
            gaps += f" CEO revision request: {feedback[:900]}"
            advice += " Re-read the same source; the revision does not imply new independent evidence."
        lock.assert_owned()
        report = missions.file_report(mission_id, missions.FilingReport(
            revision=revision, evidence={code: {} for code in codes}, gaps=gaps, advice=advice),
            ROLE, observations.__getitem__)
        audit(mission_id, "reported", revision + 1)
        return report
    except HTTPException as error:
        if error.status_code != 409:
            raise
        audit(mission_id, "superseded", revision)
        return None
    finally:
        lock.release()


def main():
    mission_id = staging_target()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    while True:
        try:
            report = process(mission_id)
            if report:
                LOG.info("filing report persisted mission=%s version=%s", mission_id, report["version"])
        except Exception as error:
            # Retry a recoverable claimed revision; never log source data or
            # exception messages that could include credentials.
            LOG.error("filing processing failed mission=%s error_type=%s", mission_id, type(error).__name__)
            try:
                audit(mission_id, "processing_error", None)
            except Exception:
                LOG.error("filing error audit temporarily unavailable mission=%s", mission_id)
            time.sleep(30)
        else:
            time.sleep(5)


if __name__ == "__main__":
    main()
