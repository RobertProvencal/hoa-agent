"""The agent's seven tools.

Read tools run freely. Action tools are paused by HumanInTheLoopMiddleware
(agent.py) and only run after the signed-in person approves.

Role is enforced twice: the role filter middleware hides tools a role may not
use, and every Board-only tool checks the role again here, so a prompt or a
model mistake can never get past both.

The signed-in unit always comes from the session (runtime context), never
from the model's arguments, so the agent cannot file a request for someone
else's unit.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Literal

from langchain.tools import ToolRuntime, tool

from hoa_agent import store
from hoa_agent.context import Session
from hoa_agent.retrieval import format_results, search

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
FINE_SCHEDULE = json.loads((DATA_DIR / "fine_schedule.json").read_text(encoding="utf-8"))

FineCategory = Literal["trash", "parking", "noise", "pet", "exterior_change", "short_term_rental", "fire_safety"]
BoardTopic = Literal["fine_waiver", "late_fee_waiver", "hearing_request", "payment_plan", "neighbor_dispute", "other"]


class RoleError(Exception):
    pass


def _require_board(session: Session) -> None:
    if session.role != "board":
        raise RoleError("This action is for board members only.")


def _fmt_request(r: dict) -> str:
    line = f"{r['id']} | {r['kind']} | unit {r['unit']} | {r['status']} | {r['summary']}"
    if r.get("topic"):
        line += f" | topic: {r['topic']}"
    if r["status"] in ("approved", "denied"):
        line += f" | decided at the {r['meeting_date']} meeting: {r['decision_reason']}"
    return line


# ---------- read tools ----------

@tool
def search_hoa_documents(query: str) -> str:
    """Search the Aspen Ridge governing documents (Declaration, Rules, Enforcement
    Policy, Architectural Review, Amenities, Assessments, Maintenance, Governance, Bylaws).

    Returns the most relevant sections, each starting with a citation ID like [RR-2].
    Use specific keywords, e.g. "guest parking 72 hours" or "solar panels approval".
    """
    return format_results(search(query))


@tool
def lookup_fine_schedule(category: FineCategory, occurrence: Literal["first", "second", "continuing"] = "first") -> str:
    """Look up the official fine for a violation category from the Fine Schedule [FS-2].

    occurrence: "first", "second" (within 12 months) or "continuing".
    """
    entry = FINE_SCHEDULE["categories"][category]
    amount = entry[occurrence]
    amount_text = f"${amount}" if isinstance(amount, int) else amount
    return (
        f"[FS-2] {entry['label']}, {occurrence} fine: {amount_text}. "
        f"Fines for one continuing violation are capped at ${FINE_SCHEDULE['monthly_cap_per_violation']} per month. "
        "A first violation normally gets a courtesy notice before any fine [FS-1]."
    )


@tool
def list_my_requests(runtime: ToolRuntime[Session]) -> str:
    """List the maintenance and Board requests for the signed-in person's own unit, with their status."""
    s = runtime.context
    if not s.unit:
        return "No unit is associated with this session."
    rows = store.list_requests(s.db_path, unit=s.unit)
    return "\n".join(_fmt_request(r) for r in rows) or f"No requests found for unit {s.unit}."


@tool
def list_pending_board_requests(runtime: ToolRuntime[Session]) -> str:
    """BOARD MEMBERS ONLY. List Board requests waiting for a Board decision."""
    try:
        _require_board(runtime.context)
    except RoleError as e:
        return str(e)
    rows = store.list_requests(runtime.context.db_path, kind="board", status="pending")
    return "\n".join(_fmt_request(r) for r in rows) or "No pending Board requests."


# ---------- action tools (paused for approval) ----------

@tool
def create_maintenance_request(location: str, description: str, urgency: Literal["emergency", "urgent", "routine"],
                               runtime: ToolRuntime[Session]) -> str:
    """Submit a maintenance request for the signed-in person's unit, for an item the
    ASSOCIATION maintains (roof, gutters, siding, exterior paint, common areas) [CCR-4] [MT-1].
    Never for owner-responsibility items like water heaters, windows, garage doors or appliances [CCR-5].
    Urgency levels and response targets are in [MT-2]. The person must approve before it is submitted.
    """
    s = runtime.context
    if not s.unit:
        return "Cannot submit: no unit is associated with this session."
    r = store.create_request(s.db_path, kind="maintenance", unit=s.unit, topic=urgency, location=location,
                             summary=description)
    return f"Submitted maintenance request {r['id']} for unit {s.unit} ({urgency})."


@tool
def submit_board_request(topic: BoardTopic, summary: str, runtime: ToolRuntime[Session]) -> str:
    """RESIDENTS. Put a written request on the Board's agenda for something only the Board
    can decide [GV-2]: a fine or late-fee waiver, a hearing, a payment plan, or a dispute
    management can't resolve. This decides nothing; the Board votes at a meeting [BL-3].
    The person must approve before it is submitted.
    """
    s = runtime.context
    if s.role != "resident":
        return "Board members bring matters to the Board directly; this tool is for residents."
    if not s.unit:
        return "Cannot submit: no unit is associated with this session."
    r = store.create_request(s.db_path, kind="board", unit=s.unit, topic=topic, summary=summary)
    return f"Submitted Board request {r['id']} for unit {s.unit}. Status: pending until the Board decides."


@tool
def record_board_decision(request_id: str, decision: Literal["approved", "denied"], reason: str, meeting_date: str,
                          runtime: ToolRuntime[Session]) -> str:
    """BOARD MEMBERS ONLY. Record a decision the Board ALREADY MADE by a vote at a meeting [BL-3].
    meeting_date: the date of that meeting, YYYY-MM-DD. Never use this to make a decision
    on the Board's behalf. A director may not record a decision on their own unit's
    request [BL-6]. The board member must approve before it is saved.
    """
    s = runtime.context
    try:
        _require_board(s)
    except RoleError as e:
        return str(e)
    r = store.get_request(s.db_path, request_id)
    if r is None or r["kind"] != "board":
        return f"No Board request {request_id} found."
    if r["status"] != "pending":
        return f"{request_id} was already decided ({r['status']})."
    if s.unit and r["unit"] == s.unit:
        return f"Not recorded: {request_id} is for your own unit. A director with a personal interest may not act on it [BL-6]."
    try:
        met = date.fromisoformat(meeting_date)
    except ValueError:
        return "Not recorded: meeting_date must be the meeting's date as YYYY-MM-DD."
    if met > date.today():
        return "Not recorded: the meeting date is in the future. Record decisions only after the Board votes [BL-3]."
    r = store.record_decision(s.db_path, request_id, decision=decision, reason=reason,
                              meeting_date=meeting_date, decided_by_unit=s.unit)
    return f"Recorded: {request_id} {decision} at the {meeting_date} meeting. The resident will see it in their requests."


# ---------- role sets ----------

SHARED_TOOLS = [search_hoa_documents, lookup_fine_schedule, list_my_requests, create_maintenance_request]
RESIDENT_ONLY = [submit_board_request]
BOARD_ONLY = [list_pending_board_requests, record_board_decision]

ALL_TOOLS = SHARED_TOOLS + RESIDENT_ONLY + BOARD_ONLY
TOOLS_BY_ROLE = {
    "resident": {t.name for t in SHARED_TOOLS + RESIDENT_ONLY},
    "board": {t.name for t in SHARED_TOOLS + BOARD_ONLY},
}
ACTION_TOOL_NAMES = {"create_maintenance_request", "submit_board_request", "record_board_decision"}
BOARD_ONLY_NAMES = {t.name for t in BOARD_ONLY}
