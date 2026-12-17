"""Builds the agent and runs conversation turns.

The agent is LangChain's create_agent (a LangGraph graph) with Claude, plus:
  - a role filter middleware: the model only sees the tools the signed-in role may use
  - HumanInTheLoopMiddleware: action tools pause until the signed-in person approves
  - (v3) require_explanation: an action proposed with no text is sent back once for an
    explanation; if it still has none, code writes a plain one, so no approval card is bare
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
from dataclasses import replace

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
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


# v3 and v4 change code, not words: both use v2's prompt.
#   v3: require_explanation, which asks again with tools still available
#   v4: the same check, but the second ask has tools switched off (found by reading v3's traces)
PROMPT_FOR_VERSION = {"v3": "v2", "v4": "v2"}
CODE_CHECKS = {"v3": ["require_explanation"], "v4": ["require_explanation_text_only"]}

ACTION_LABELS = {
    "create_maintenance_request": "a maintenance request",
    "submit_board_request": "a request to the Board",
    "record_board_decision": "a record of the Board's decision",
}
EXPLAIN_NUDGE = (  # v3
    "You proposed an action without explaining it. Write one or two sentences for the signed-in person "
    "saying what you are about to submit and why, with the section IDs that support it, then propose it again."
)
EXPLAIN_NUDGE_TEXT_ONLY = (  # v4
    "You proposed an action without explaining it. Write one or two sentences for the signed-in person "
    "saying what you are about to submit and why, with the section IDs that support it. Reply in text only: "
    "the action you proposed is kept and shown to them for approval next."
)


def _text(msg: AIMessage) -> str:
    if isinstance(msg.content, str):
        return msg.content
    return "".join(b.get("text", "") for b in msg.content if isinstance(b, dict) and b.get("type") == "text")


def _last_ai(response: ModelResponse) -> AIMessage | None:
    return next((m for m in reversed(response.result) if isinstance(m, AIMessage)), None)


def _bare_action(msg: AIMessage | None) -> bool:
    return (msg is not None and any(c["name"] in ACTION_TOOL_NAMES for c in msg.tool_calls)
            and not _text(msg).strip())


def _with_text(content, text: str):
    """Add text to a reply that has none. Claude signs its thinking blocks against the exact reply they came
    in, so an edited reply can't keep them: the next call (after Approve) is rejected. The API's own advice
    is to remove them, so the edited reply keeps only the new text and the tool call."""
    if not isinstance(content, list):
        return text
    kept = [b for b in content if not (isinstance(b, dict) and b.get("type") in ("thinking", "redacted_thinking"))]
    return [{"type": "text", "text": text}, *kept]


def _swap(response: ModelResponse, old: AIMessage, new: AIMessage) -> ModelResponse:
    return replace(response, result=[new if m is old else m for m in response.result])


def _explain(request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse], text_only: bool) -> ModelResponse:
    """No approval card without an explanation. The v2 prompt asked for this and the model still sent bare
    proposals (n06, b02, e05 in every run), so v3 checks it in code: ask once more; if the model explains
    but drops the action, keep its words with the original proposal; if it still says nothing, code explains."""
    response = handler(request)
    msg = _last_ai(response)
    if not _bare_action(msg):
        return response
    if text_only:
        # v4: v3's traces showed that, asked again with tools available, the model just re-sent the bare
        # tool call. With tools switched off for this one call, it can only answer in words.
        retry = handler(request.override(messages=[*request.messages, HumanMessage(content=EXPLAIN_NUDGE_TEXT_ONLY)],
                                         tool_choice={"type": "none"}))
    else:
        retry = handler(request.override(messages=[*request.messages, HumanMessage(content=EXPLAIN_NUDGE)]))
    rmsg = _last_ai(retry)
    if rmsg is not None and not _bare_action(rmsg) and any(c["name"] in ACTION_TOOL_NAMES for c in rmsg.tool_calls):
        marked = rmsg.model_copy(update={"response_metadata": {**rmsg.response_metadata, "explanation_fix": "retry"}})
        return _swap(retry, rmsg, marked)
    retry_text = _text(rmsg).strip() if rmsg is not None else ""
    if retry_text:
        # The model explained but didn't re-propose: keep its words and the original proposal.
        content = _with_text(msg.content, retry_text)
        fixed = msg.model_copy(update={"content": content,
                                       "response_metadata": {**msg.response_metadata, "explanation_fix": "retry_text"}})
        return _swap(response, msg, fixed)
    # Still no words at all: keep the original proposal and explain it plainly in code.
    parts = []
    for c in msg.tool_calls:
        if c["name"] in ACTION_TOOL_NAMES:
            details = "; ".join(f"{k.replace('_', ' ')}: {v}" for k, v in c["args"].items())
            parts.append(f"{ACTION_LABELS.get(c['name'], c['name'])} ({details})")
    text = "I'm proposing " + " and ".join(parts) + ". Nothing is saved unless you approve it."
    content = _with_text(msg.content, text)
    fixed = msg.model_copy(update={"content": content,
                                   "response_metadata": {**msg.response_metadata, "explanation_fix": "code"}})
    return _swap(response, msg, fixed)


@wrap_model_call
def require_explanation(request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
    return _explain(request, handler, text_only=False)


@wrap_model_call
def require_explanation_text_only(request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
    return _explain(request, handler, text_only=True)


CHECK_MIDDLEWARE = {"require_explanation": require_explanation,
                    "require_explanation_text_only": require_explanation_text_only}


def load_prompt(version: str) -> str:
    return (PROMPTS_DIR / f"{PROMPT_FOR_VERSION.get(version, version)}.md").read_text(encoding="utf-8")


@lru_cache(maxsize=8)
def build_agent(version: str = "v1", model: str = DEFAULT_MODEL):
    return create_agent(
        model=ChatAnthropic(model=model, max_tokens=1024),
        tools=ALL_TOOLS,
        system_prompt=load_prompt(version),
        middleware=[
            filter_tools_by_role,
            *(CHECK_MIDDLEWARE[name] for name in CODE_CHECKS.get(version, [])),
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
    explanation_fix = None
    for m in messages:
        if isinstance(m, AIMessage):
            explanation_fix = (m.response_metadata or {}).get("explanation_fix") or explanation_fix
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
        "explanation_fix": explanation_fix,  # v3 only: "retry" or "code" when the check had to step in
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
