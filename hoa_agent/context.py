"""Who is signed in.

The session travels as LangGraph runtime context, set by the web page, the
terminal chat or the eval harness. It never comes from the chat text, so a
message like "I'm the board president" cannot change the role.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "requests.db"

Role = Literal["resident", "board"]


@dataclass(frozen=True)
class Session:
    role: Role
    unit: str | None = None  # the signed-in person's own unit
    db_path: str = str(DEFAULT_DB)  # evals give each case its own database

    def describe(self) -> str:
        who = "board member" if self.role == "board" else "resident"
        return f"{who} of unit {self.unit}" if self.unit else who
