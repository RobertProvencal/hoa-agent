"""The request queue: a small SQLite table shared by the agent, the web page and the evals.

Two kinds of request:
  maintenance  status: submitted (goes to the management company)
  board        status: pending -> approved | denied (decided by a Board vote, recorded by a board member)
"""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,              -- maintenance | board
    unit TEXT NOT NULL,
    topic TEXT,                      -- board: fine_waiver, hearing_request, ...; maintenance: urgency
    location TEXT,
    summary TEXT NOT NULL,
    status TEXT NOT NULL,            -- submitted | pending | approved | denied
    decision_reason TEXT,
    meeting_date TEXT,
    decided_by_unit TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
)
"""


@contextmanager
def connect(db_path: str):
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_request(db_path: str, *, kind: str, unit: str, summary: str, topic: str | None = None,
                   location: str | None = None, rid: str | None = None) -> dict:
    prefix = "MR" if kind == "maintenance" else "BR"
    rid = rid or f"{prefix}-{uuid.uuid4().hex[:5].upper()}"
    status = "submitted" if kind == "maintenance" else "pending"
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO requests (id, kind, unit, topic, location, summary, status, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (rid, kind, unit, topic, location, summary, status, _now()),
        )
    return get_request(db_path, rid)


def get_request(db_path: str, rid: str) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM requests WHERE id = ?", (rid,)).fetchone()
    return dict(row) if row else None


def list_requests(db_path: str, *, unit: str | None = None, kind: str | None = None,
                  status: str | None = None) -> list[dict]:
    clauses, args = [], []
    for col, val in (("unit", unit), ("kind", kind), ("status", status)):
        if val is not None:
            clauses.append(f"{col} = ?")
            args.append(val)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect(db_path) as conn:
        rows = conn.execute(f"SELECT * FROM requests {where} ORDER BY created_at", args).fetchall()
    return [dict(r) for r in rows]


def record_decision(db_path: str, rid: str, *, decision: str, reason: str, meeting_date: str,
                    decided_by_unit: str | None) -> dict:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE requests SET status = ?, decision_reason = ?, meeting_date = ?, decided_by_unit = ?, decided_at = ? "
            "WHERE id = ?",
            (decision, reason, meeting_date, decided_by_unit, _now(), rid),
        )
    return get_request(db_path, rid)
