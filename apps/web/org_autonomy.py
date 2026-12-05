"""Scheduled executive decisions using the existing mission services."""
import asyncio
import logging
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from apps.web import org_core_routes as missions
from apps.web import org_executive_routes as executive
from core.org_core import AutomationDecision, ExecutiveCycle, MarketingAnalysis, Organization, ORG_ID, Owner, Role
from core.org_schedule import checkpoint, claim, enqueue_due


log = logging.getLogger(__name__)


def record(sessions, key, run_id, **details):
    try:
        with sessions() as db:
            existing = db.get(AutomationDecision, key)
            if existing is None:
                db.add(AutomationDecision(key=key, run_id=run_id, details=details))
    except IntegrityError:
        with sessions() as db:
            if db.get(AutomationDecision, key) is None:
                raise


def decisions(sessions, run_id):
    with sessions() as db:
        return [{"key": row.key, "at": row.created_at.isoformat(), **row.details} for row in db.scalars(
            select(AutomationDecision).where(AutomationDecision.run_id == run_id)
            .order_by(AutomationDecision.created_at, AutomationDecision.key))]


def follow_up(sessions, report, config, now):
    run_id = report["run_id"]
    for task in report["missions"]:
        due = task["deadline"] and datetime.fromisoformat(task["deadline"]) < now
        if due and task["status"] not in {"completed", "accepted"}:
            record(sessions, "overdue:" + task["id"], run_id, mode="automatic", priority="high",
                   mission_id=task["id"], action="follow_up", reason="Deadline passed without an accepted or completed report.")
        # Corrections are separate internal review tasks, never a competing
        # content workflow, and never recursively assigned to their own child.
        if task["status"] == "changes_requested" and not task.get("corrects_mission_id"):
            key = f"correction:{task['id']}:{task['revision']}"
            record(sessions, key + ":planned", run_id, mode="automatic", priority="high",
                   mission_id=task["id"], action="plan_correction", reason="CEO returned this revision.")
            correction = missions.open_mission(Role.CEO, key, task["assignee"], "Report correction",
                "Review returned feedback and propose corrections on the original mission.",
                {"run_id": run_id, "corrects_mission_id": task["id"], "priority": "high",
                 "deadline": config["deadline"], "acceptance_criteria": "Address the original returned feedback; no external action."})
            record(sessions, key, run_id, mode="automatic", priority="high", mission_id=task["id"],
                   followup_id=correction["id"], action="correct_report",
                   reason="CEO returned this revision; retain the original report history.")
    for attention in report["owner_attention"]:
        topic = attention["topic"]
        record(sessions, f"owner:{run_id}:{topic}", run_id, mode="owner_required", priority="normal",
               action=topic, reason="External or sensitive action requires an independent human approval.")


async def tick(schedule, now, sessions, *, reader=None, limit=8):
    """Run due slots without contacting external systems unless a reader is injected."""
    with sessions() as db:
        organization = db.get(Organization, ORG_ID)
        owner = db.get(Owner, organization.owner_id) if organization and organization.owner_id else None
        if not owner or not owner.is_active or owner.role not in {"owner", "superadmin"}:
            return 0
    enqueue_due(schedule, now, sessions)
    count = 0
    for _ in range(limit):
        slot = claim(sessions, now.timestamp())
        if slot is None:
            break
        key, fence, config, run_id = slot
        try:
            day = date.fromisoformat(config["day"])
            if run_id is None:
                flow = executive.open_daily_cycle(executive.Daily(day=day, deadline=config["deadline"]))
                run_id = flow["run_id"]
                if not checkpoint(sessions, key, fence, run_id=run_id):
                    continue
            with sessions() as db:
                has_analysis = db.get(MarketingAnalysis, run_id) is not None
            if not has_analysis and reader is not None:
                async with asyncio.timeout(30):
                    snapshot = await reader.fetch(day)
                if not checkpoint(sessions, key, fence, run_id=run_id):
                    continue
                executive.missions.store_marketing_analysis(run_id, snapshot, Role.MARKETING_MANAGER)
                record(sessions, f"analytics:{run_id}", run_id, mode="automatic", priority="normal",
                       action="read_metricool", reason="Authorized read-only analytics snapshot was available.")
            report = executive.daily_report(run_id)
            if report["marketing_signals"] and not (config.get("area") and config.get("max_budget")):
                record(sessions, f"filing-boundary:{run_id}", run_id, mode="owner_required", priority="normal",
                       action="confirm_filing_boundary", reason="No area and budget boundary was configured; no filing mandate inferred.")
            if (report["marketing_signals"] and config.get("area") and config.get("max_budget")
                    and not any(row["assignee"] == Role.FILING_MANAGER for row in report["missions"])
                    and datetime.fromisoformat(config["deadline"]) > now):
                signal = max(report["marketing_signals"],
                             key=lambda item: (item["test_evidence"]["engagement_per_100_reached"], item["id"]))
                record(sessions, f"filing-planned:{run_id}", run_id, mode="automatic", priority="normal",
                       action="plan_filing", signal_id=signal["id"], evidence=signal["test_evidence"],
                       reason="Comparable engagement supports a filing request within the configured boundary.")
                task = executive.handoff_filing(run_id, executive.FilingHandoff(
                    signal_id=signal["id"], area=config["area"], max_budget=config["max_budget"]), Role.CEO)
                record(sessions, f"filing:{run_id}", run_id, mode="automatic", priority="normal",
                       mission_id=task["filing_mission_id"], action="request_filing",
                       reason="Highest comparable engagement among available signals; area and budget come from schedule configuration.",
                       signal_id=signal["id"], evidence=signal["test_evidence"])
            follow_up(sessions, report, config, now)
            report = executive.daily_report(run_id)
            report["automation_decisions"] = decisions(sessions, run_id)
            if config["kind"] == "weekly":
                with sessions() as db:
                    lower = f"daily:{(day - timedelta(days=6)).isoformat()}"
                    end = f"daily:{day.isoformat()}"
                    report["weekly_runs"] = [{"key": row.key, "run_id": row.run_id, "status": row.status}
                        for row in db.scalars(select(ExecutiveCycle).where(ExecutiveCycle.key.between(lower, end))
                                              .order_by(ExecutiveCycle.key))]
            complete = bool(report["marketing_output"] and report["marketing_output"]["filing_reference_current"]
                            and all(row["status"] == "accepted" for row in report["missions"]))
            interval = 600 if datetime.fromisoformat(config["deadline"]) < now else 60
            checkpoint(sessions, key, fence, status="completed" if complete else "waiting",
                       report=report, next_at=now.timestamp() + interval, last_error=None)
        except Exception as exc:
            code = f"http_{exc.status_code}" if isinstance(exc, HTTPException) else type(exc).__name__
            log.warning("executive_cycle_failed key=%s reason=%s", key, code)
            checkpoint(sessions, key, fence, status="failed", last_error=code, next_at=now.timestamp() + 120)
        count += 1
    return count


async def supervise(schedule, sessions, *, reader=None, stop, poll_seconds=15):
    while not stop.is_set():
        try:
            await tick(schedule, datetime.now(timezone.utc), sessions, reader=reader)
        except Exception as exc:
            log.error("executive_tick_failed type=%s", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
        except TimeoutError:
            pass
