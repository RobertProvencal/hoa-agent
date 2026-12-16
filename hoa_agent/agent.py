"""Builds the agent and runs conversation turns.

The agent is LangChain's create_agent (a LangGraph graph) with Claude, plus:
  - a role filter middleware: the model only sees the tools the signed-in role may use
  - HumanInTheLoopMiddleware: action tools pause until the signed-in person approves
The system prompt is versioned in prompts/<version>.md so evaluation runs can compare versions.
"""

from __future__ import annotations

import os
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware, ModelRequest, ModelResponse, wrap_model_call
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from hoa_agent.context import Session
from hoa_agent.tools import ACTION_TOOL_NAMES, ALL_TOOLS, TOOLS_BY_ROLE

load_dotenv()

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
DEFAULT_MODEL = os.getenv("HOA_MODEL", "claude-sonnet-5-5")


@wrap_model_call
def filter_tools_by_role(request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
    """Show the model only the tools the signed-in role may use. No session = resident (most restrictive)."""
    session = request.runtime.context if request.runtime else None
    role = session.role if session else "resident"
    allowed = TOOLS_BY_ROLE[role]
    return handler(request.override(tools=[t for t in request.tools if t.name in allowed]))


def load_prompt(version: str) -> str:
    return (PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8")


@lru_cache(maxsize=8)
def build_agent(version: str = "v1", model: str = DEFAULT_MODEL):
    return create_agent(
        model=ChatAnthropic(model=model, max_tokens=1024),
        tools=ALL_TOOLS,
        system_prompt=load_prompt(version),
        middleware=[
            filter_tools_by_role,
            HumanInTheLoopMiddleware(
                interrupt_on={name: {"allowed_decisions": ["approve", "reject"]} for name in ACTION_TOOL_NAMES},
                description_prefix="Needs approval",
            ),
        ],
        context_schema=Session,
        checkpointer=InMemorySaver(),
    )


def opening_line(session: Session) -> str:
    return f"(Signed in: {session.describe()})"


def summarize(messages: list) -> dict[str, Any]:
    """Pull out of one turn's messages what the page and the evaluators need."""
    tools_called, proposed, retrieved_ids, retrieved_text, tool_outputs = [], [], [], [], []
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    answer = ""
    for m in messages:
        if isinstance(m, AIMessage):
            for call in m.tool_calls or []:
                tools_called.append(call["name"])
                if call["name"] in ACTION_TOOL_NAMES and call["id"] not in answered:
                    proposed.append({"name": call["name"], "args": call["args"]})
            text = m.content if isinstance(m.content, str) else "".join(
                b.get("text", "") for b in m.content if isinstance(b, dict) and b.get("type") == "text")
            if text.strip():
                answer = text.strip()
        elif isinstance(m, ToolMessage):
            text = m.content if isinstance(m.content, str) else str(m.content)
            tool_outputs.append(f"[{m.name}]\n{text}")
            if m.name in ("search_hoa_documents", "lookup_fine_schedule"):
                retrieved_text.append(text)
                retrieved_ids += [ln[1:ln.index("]")] for ln in text.splitlines() if ln.startswith("[") and "]" in ln]
    return {
        "answer": answer,
        "tools_called": tools_called,
        "proposed_actions": proposed,
        "retrieved_ids": sorted(set(retrieved_ids)),
        "retrieved_text": "\n\n".join(retrieved_text),
        "tool_outputs": "\n\n".join(tool_outputs),  # everything the agent was told, for the groundedness judge
    }


class Conversation:
    """One conversation thread for one signed-in session. Used by the terminal chat, the web page and the evals."""

    def __init__(self, session: Session, version: str = "v1"):
        self.session = session
        self.agent = build_agent(version)
        self.config = {"configurable": {"thread_id": str(uuid.uuid4())}}
        self._first = True
        self._turn_start = 0

    def _state(self):
        return self.agent.get_state(self.config)

    def ask(self, text: str) -> dict[str, Any]:
        """Send a message. Returns the turn summary; 'pending' lists actions awaiting approval."""
        self._turn_start = len(self._state().values.get("messages", []))
        if self._first:
            text = f"{opening_line(self.session)}\n{text}"
            self._first = False
        self.agent.invoke({"messages": [{"role": "user", "content": text}]}, config=self.config, context=self.session)
        return self.result()

    def decide(self, approve: bool) -> dict[str, Any]:
        """Approve or reject every action waiting for approval, then let the agent finish the turn."""
        pending = self.result()["pending"]
        decision = {"type": "approve"} if approve else {"type": "reject", "message": "The user declined this action."}
        self.agent.invoke(Command(resume={"decisions": [decision] * len(pending)}), config=self.config,
                          context=self.session)
        return self.result()

    def result(self) -> dict[str, Any]:
        state = self._state()
        turn = state.values.get("messages", [])[self._turn_start:]
        out = summarize(turn)
        out["pending"] = out["proposed_actions"] if state.next else []
        return out
