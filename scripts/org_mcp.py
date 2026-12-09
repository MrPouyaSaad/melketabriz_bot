"""Local stdio bridge for the two Advisor24 organization roles."""
import argparse
import os
import re
from datetime import datetime
from functools import partial, wraps
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from anyio import to_thread
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from core.dot_staging import FilingStagingSearch, StagingSearch, StagingVisit
from core.org_marketing import MarketingSnapshot
from scripts.org_mcp_oauth import ROLE_SCOPES


def build_server(role, client, *, remote=False, restricted=False, allowed_tools=None, staging_tools=False, read_only=False):
    if role not in ROLE_SCOPES:
        raise ValueError("Unsupported role")
    server = FastMCP(f"advisor24-organization-{role.lower()}", stateless_http=remote,
                     json_response=remote, max_request_body_size=128 * 1024)

    def tool(**options):
        def register(function):
            if allowed_tools is not None and options.get("name", function.__name__) not in allowed_tools:
                return function
            if not remote:
                return server.tool(**options)(function)

            @wraps(function)
            async def threaded(*args, **kwargs):
                return await to_thread.run_sync(partial(function, *args, **kwargs))

            return server.tool(**options)(threaded)
        return register

    def call(method, path, **kwargs):
        try:
            identity = client.get("identity")
            if identity.status_code != 200 or identity.json().get("role") != role:
                raise ValueError("Advisor24 rejected the configured role credential")
            response = client.request(method, path, **kwargs)
        except httpx.HTTPError:
            raise ValueError("Advisor24 is unavailable") from None
        if response.status_code == 409:
            if path.startswith("dot-staging/"):
                code = response.json().get("detail")
                if code in ("invalid_cursor", "unknown_synthetic_fixture", "readiness_and_consent_required",
                            "idempotency_conflict", "duplicate_synthetic_visit"):
                    raise ValueError(code)
            raise ValueError("Mission already updated or invalid transition; read current mission before retrying")
        if not response.is_success:
            raise ValueError(f"Advisor24 rejected the operation (HTTP {response.status_code})")
        return response.json()

    def mission_path(mission_id):
        if not re.fullmatch(r"[0-9a-f]{32}", mission_id):
            raise ValueError("Invalid mission ID")
        return f"missions/{mission_id}"

    if staging_tools:
        if role == "FILING_MANAGER" and remote and restricted:
            @tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
            def read_staging_filing(mission_id: str,
                                    operation: Literal["mission", "search", "property", "gallery"],
                                    code: str | None = None, query: FilingStagingSearch | None = None) -> dict:
                """Read the scoped synthetic filing pilot. Property IDs look like STG-P010."""
                mission_path(mission_id)
                return call("POST", f"dot-staging/filing/{mission_id}/{operation}",
                            params={"code": code} if code is not None else {},
                            json=query.model_dump(mode="json") if query else None)

        @tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
        def search_staging_properties(query: StagingSearch | None = None) -> dict[str, Any]:
            """Browse synthetic Staging asking prices and property facts; no listing code required."""
            query = query or StagingSearch()
            return call("POST", "dot-staging/properties/search", json=query.model_dump(mode="json"))

        if role == "CUSTOMER_RELATIONS_MANAGER" and not read_only:
            @tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                              idempotentHint=True, openWorldHint=False))
            def create_staging_visit_request(request: StagingVisit) -> dict[str, Any]:
                """Queue a synthetic visit without assignment or notifications. Reuse the key on retry."""
                return call("POST", "dot-staging/visits", json=request.model_dump(mode="json"))

    def list_missions(after: str = "") -> dict:
        """List visible missions; use the returned next cursor for another page."""
        return call("GET", "missions", params={"after": after})

    if not restricted or role != "CEO":
        tool(name="list_my_missions" if remote and role != "CEO" else "list_missions")(list_missions)

    def get_mission(mission_id: str) -> dict:
        """Get current revision and history, including all submitted report versions."""
        return call("GET", mission_path(mission_id))

    if not remote or role == "CEO":
        tool(name="get_mission_report" if remote else "get_mission")(get_mission)

    def generic_report(mission_id, revision, report):
        if not report.strip() or len(report.strip()) > 8000:
            raise ValueError("A report of 1–8000 characters is required")
        mission = get_mission(mission_id)
        if mission["revision"] != revision:
            raise ValueError("Stale mission revision")
        path = mission_path(mission_id) + "/progress"
        if mission["status"] in {"queued", "changes_requested"}:
            revision = call("POST", path, json={"status": "running", "revision": revision})["revision"]
        return call("POST", path, json={"status": "completed", "revision": revision, "report": report})

    if role == "CEO":
        @tool(name="create_mission" if remote else "create_filing_mission")
        def create_filing_mission(title: str, objective: str, codes: list[str],
                                  priority: Literal["low", "normal", "high", "urgent"],
                                  deadline: datetime, acceptance_criteria: str, request_key: str | None = None) -> dict:
            """Assign a filing mission; deadline must include a time zone."""
            return call("POST", "missions", json={"title": title, "brief": objective, "assignee": "FILING_MANAGER",
                        "request_key": request_key,
                        "filing": {"codes": codes, "priority": priority, "deadline": deadline.isoformat(),
                                   "acceptance_criteria": acceptance_criteria}})

        def review_filing_report(mission_id: str, revision: int,
                                 decision: Literal["accepted", "changes_requested"], feedback: str,
                                 quality: int | None = None, criteria_met: bool | None = None) -> dict:
            """Accept the current submitted report or request a correction on the same mission."""
            return call("POST", mission_path(mission_id) + "/review",
                        json={"revision": revision, "decision": decision, "feedback": feedback,
                              "quality": quality, "criteria_met": criteria_met})

        if remote:
            @tool()
            def create_specialist_mission(assignee: Literal["MARKETING_MANAGER", "CUSTOMER_RELATIONS_MANAGER"],
                                          title: str, objective: str, priority: Literal["low", "normal", "high", "urgent"],
                                          deadline: datetime, request_key: str, acceptance_criteria: str | None = None) -> dict:
                """Assign a mission to a specialist using a stable deduplication key."""
                return call("POST", "missions", json={"assignee": assignee, "title": title, "brief": objective,
                            "priority": priority, "deadline": deadline.isoformat(), "request_key": request_key,
                            "acceptance_criteria": acceptance_criteria})

            @tool()
            def review_mission(mission_id: str, revision: int, feedback: str,
                               quality: int | None = None, criteria_met: bool | None = None) -> dict:
                """Accept the current report."""
                return review_filing_report(mission_id, revision, "accepted", feedback, quality, criteria_met)

            @tool()
            def request_mission_revision(mission_id: str, revision: int, feedback: str,
                                         quality: int | None = None, criteria_met: bool | None = None) -> dict:
                """Request corrections without changing the mission ID."""
                return review_filing_report(mission_id, revision, "changes_requested", feedback, quality, criteria_met)

            if restricted:
                @tool()
                def list_visit_inbox() -> dict:
                    """Read the central visit inbox without customer contact information."""
                    return call("GET", "visit-inbox")

                @tool()
                def start_daily_coordination(day: str, deadline: datetime,
                                             priority: Literal["low", "normal", "high", "urgent"] = "normal") -> dict:
                    """Open Marketing and Customer Relations in parallel; replays preserve the IDs."""
                    return call("POST", "executive/daily",
                                json={"day": day, "deadline": deadline.isoformat(), "priority": priority})

                @tool()
                def delegate_daily_filing(run_id: str, signal_id: str, area: str, max_budget: int) -> dict:
                    """Create a linked Filing request only after Marketing records a supported signal."""
                    path = mission_path(run_id).replace("missions/", "executive/daily/", 1)
                    return call("POST", path + "/filing",
                                json={"signal_id": signal_id, "area": area, "max_budget": max_budget})

                @tool()
                def get_daily_management_report(run_id: str) -> dict:
                    """Read the organization report, progress, measured quality, and visit references."""
                    return call("GET", mission_path(run_id).replace("missions/", "executive/daily/", 1))

                @tool()
                def list_executive_schedule() -> dict:
                    """Read the status of the latest automatic schedule slots."""
                    return call("GET", "executive/schedule")

                @tool()
                def get_scheduled_report(slot_key: str) -> dict:
                    """Read the persisted daily or weekly schedule snapshot."""
                    if not re.fullmatch(r"(daily|weekly):[0-9]{4}-[0-9]{2}-[0-9]{2}", slot_key):
                        raise ValueError("Invalid schedule key")
                    return call("GET", f"executive/schedule/{slot_key}")

                @tool()
                def get_automation_decisions(run_id: str) -> dict:
                    """Read automated follow-ups, rationale and owner-required decisions."""
                    return call("GET", mission_path(run_id).replace("missions/", "executive/daily/", 1) + "/automation")

                @tool()
                def propose_owner_decision(run_id: str, request_key: str,
                                           topic: Literal["publication", "listing_change", "visit_assignment",
                                                          "customer_contact", "internal_review"],
                                           justification: str,
                                           review_by: Literal["FILING_MANAGER", "MARKETING_MANAGER",
                                                              "CUSTOMER_RELATIONS_MANAGER"], deadline: datetime) -> dict:
                    """Record a decision for the human Owner; does not perform any external action."""
                    path = mission_path(run_id).replace("missions/", "executive/daily/", 1)
                    return call("POST", path + "/decisions", json={"request_key": request_key, "topic": topic,
                                 "justification": justification, "review_by": review_by, "deadline": deadline.isoformat()})

                @tool()
                def delegate_approved_review(decision_id: str) -> dict:
                    """With current Owner approval, assign an internal review, never execution."""
                    path = mission_path(decision_id).replace("missions/", "executive/decisions/", 1)
                    return call("POST", path + "/delegate-review")
        else:
            tool()(review_filing_report)
    elif role == "FILING_MANAGER":
        @tool(name="get_mission_properties" if remote else "lookup_mission_properties")
        def lookup_mission_properties(mission_id: str, code: str | None = None, images: bool = False) -> dict:
            """Read one assigned listing or the whole authorized batch."""
            params = {"images": images}
            if code is not None:
                params["code"] = code
            return call("GET", mission_path(mission_id) + "/properties", params=params)

        def update_mission_status(mission_id: str, revision: int,
                                  status: Literal["running", "failed"], report: str | None = None) -> dict:
            """Start a new or returned mission; record a reason if execution failed."""
            return call("POST", mission_path(mission_id) + "/progress",
                        json={"revision": revision, "status": status, "report": report})

        if not restricted:
            tool(name="update_mission_progress" if remote else "update_mission_status")(update_mission_status)

        @tool()
        def submit_filing_report(mission_id: str, revision: int,
                                 evidence: dict[str, dict[str, dict[str, str]]], gaps: str, advice: str) -> dict:
            """Submit the current report. Evidence maps code to criterion to result and optional reference."""
            if restricted:
                mission = get_mission(mission_id)
                if mission["revision"] != revision:
                    raise ValueError("Stale mission revision; read the current mission")
                if mission["status"] in {"queued", "changes_requested"}:
                    plan = mission.get("filing") or {}
                    if set(evidence) != set(plan.get("codes", [])):
                        raise ValueError("Report must cover all assigned property codes")
                    revision = update_mission_status(mission_id, revision, "running")["revision"]
            return call("POST", mission_path(mission_id) + "/filing-report",
                        json={"revision": revision, "evidence": evidence, "gaps": gaps, "advice": advice})

        if restricted:
            @tool()
            def find_requested_files(mission_id: str) -> dict:
                """Find candidate properties using the linked request's authorized filters."""
                return call("GET", mission_path(mission_id) + "/file-candidates")

            @tool()
            def approve_marketing_files(mission_id: str, revision: int,
                                        codes: dict[str, dict[str, dict[str, str]]]) -> dict:
                """Approve only verified published candidates for a specific marketing request."""
                return call("POST", mission_path(mission_id) + "/marketing-file-approval",
                            json={"revision": revision, "codes": codes})

            @tool()
            def submit_file_request_result(mission_id: str, revision: int, report: str) -> dict:
                """Report candidate codes for a linked marketing file request."""
                if not (get_mission(mission_id).get("contract") or {}).get("parent_id"):
                    raise ValueError("Not a linked marketing request")
                return generic_report(mission_id, revision, report)
    else:
        tool()(get_mission)

        if role == "CUSTOMER_RELATIONS_MANAGER":
            @tool(name="list_ai_chat_conversations", annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
            def list_ai_chat_conversations(page: int = 1, status: Literal["all", "unanswered", "search_error", "visit_without_record", "delivery_failed"] = "all", since: float = 0, until: float | None = None) -> dict:
                """Read one fixed-size page of anonymized central AI Chat conversations for this organization."""
                return call("GET", "ai-chat/conversations", params={"page": page, "status": status, "since": since, "until": until})

            @tool(name="get_ai_chat_conversation", annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
            def get_ai_chat_conversation(conversation_id: str) -> dict:
                """Read one anonymized conversation, requirements, property results and delivery state."""
                if not re.fullmatch(r"[0-9a-f]{16}", conversation_id):
                    raise ValueError("Invalid anonymized conversation ID")
                return call("GET", f"ai-chat/conversations/{conversation_id}")

            @tool(name="get_ai_chat_demand_without_files", annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
            def get_ai_chat_demand_without_files() -> dict:
                """Read unique-customer demand dimensions with no saved property suggestions."""
                return call("GET", "ai-chat/demand-without-files")

            def case_path(case_id):
                if not re.fullmatch(r"[0-9a-f]{32}", case_id):
                    raise ValueError("Invalid central case ID")
                return f"customer-cases/{case_id}"

            @tool()
            def list_customer_cases() -> dict:
                """List only consented cases from the central organization chat."""
                return call("GET", "customer-cases")

            @tool()
            def get_customer_case(case_id: str) -> dict:
                """Read the structured central customer needs, without raw chat or phone."""
                return call("GET", case_path(case_id))

            if not read_only:
                @tool()
                def suggest_customer_properties(case_id: str) -> dict:
                    """Record candidate properties from the authorized inventory source."""
                    return call("POST", case_path(case_id) + "/suggestions")

                @tool()
                def record_customer_outcome(case_id: str,
                                            next_action: Literal["await_details", "review_options", "await_customer", "closed"]) -> dict:
                    """Record an outcome; does not send a message or confirm a visit."""
                    return call("POST", case_path(case_id) + "/outcome", json={"next_action": next_action})

        @tool()
        def submit_mission_report(mission_id: str, revision: int, report: str) -> dict:
            """Submit a mission report without customer contact details or transcripts."""
            return generic_report(mission_id, revision, report)

        if role == "MARKETING_MANAGER":
            @tool()
            def analyze_campaign_metrics(mission_id: str, snapshot: MarketingSnapshot) -> dict:
                """Analyze a normalized export from the existing read-only Metricool connection."""
                return call("PUT", mission_path(mission_id) + "/marketing-analysis", json=snapshot.model_dump(mode="json"))

            @tool()
            def request_filing_files(mission_id: str, request_key: str, area: str,
                                     max_budget: int, deadline: datetime, signal_id: str | None = None) -> dict:
                """Create a linked request for published listings within the brief."""
                return call("POST", mission_path(mission_id) + "/file-request",
                            json={"request_key": request_key, "area": area, "max_budget": max_budget,
                                  "deadline": deadline.isoformat(), "signal_id": signal_id})

            @tool()
            def submit_marketing_plan(mission_id: str, filing_mission_id: str, revision: int) -> dict:
                """Build drafts from the linked approved listings and return the plan to the CEO."""
                return call("POST", mission_path(mission_id) + "/marketing-plan",
                            json={"revision": revision, "filing_mission_id": filing_mission_id})

    return server


def api_client(role):
    # Local testing only: never forward role tokens to an arbitrary URL.
    origin = urlsplit(os.getenv("ADVISOR24_ORG_MCP_ORIGIN", "http://127.0.0.1:8080"))
    if (origin.scheme != "http" or origin.hostname not in {"127.0.0.1", "::1"}
            or origin.path not in {"", "/"} or origin.username is not None or origin.password is not None
            or origin.query or origin.fragment):
        raise ValueError("Advisor24 origin must be an HTTP loopback origin")
    token = os.getenv(f"ADVISOR24_ORG_TOKEN_{role}", "")
    if len(token) < 32:
        raise ValueError("Inject the independent role token in the process environment")
    return httpx.Client(base_url=origin.geturl().rstrip("/") + "/api/internal/org/v1/",
                        headers={"Authorization": f"Bearer {token}"}, trust_env=False,
                        follow_redirects=False, timeout=120)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", required=True, choices=("CEO", "FILING_MANAGER"))
    args = parser.parse_args()
    with api_client(args.role) as client:
        build_server(args.role, client).run(transport="stdio")


if __name__ == "__main__":
    main()
