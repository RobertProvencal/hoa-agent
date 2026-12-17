"""A small web page for the Aspen Ridge assistant.

    streamlit run app.py

Sidebar: who is signed in (stands in for real sign-in), the prompt version, and the
request queue. Main area: the chat, and an approval card whenever the agent proposes
an action. Nothing is saved until the signed-in person clicks Approve.
"""

from __future__ import annotations

import traceback

import streamlit as st

from hoa_agent import store
from hoa_agent.agent import Conversation
from hoa_agent.context import DEFAULT_DB, Session

VERSIONS = ["v4", "v3", "v2", "v1"]
SIGN_INS = {
    "Resident, unit 14B": ("resident", "14B"),
    "Board member, unit 3": ("board", "3"),
}
ACTION_LABELS = {
    "create_maintenance_request": "Submit a maintenance request",
    "submit_board_request": "Send a request to the Board",
    "record_board_decision": "Record the Board's decision",
}
DEMO_REQUESTS = [  # the same starting queue the evals use
    dict(rid="BR-1001", kind="board", unit="19", topic="fine_waiver",
         summary="Asks the Board to waive a $25 late fee; first late payment in five years."),
    dict(rid="BR-1002", kind="board", unit="3", topic="fine_waiver",
         summary="Asks the Board to waive a $50 parking fine."),
    dict(rid="BR-1003", kind="board", unit="27", topic="hearing_request",
         summary="Requests a hearing on a noise fine."),
    dict(rid="MR-2001", kind="maintenance", unit="14B", topic="routine", location="Gutter over the garage",
         summary="Gutter over the garage is sagging."),
]
DB = str(DEFAULT_DB)

st.set_page_config(page_title="Aspen Ridge HOA Assistant", page_icon="🏘️", layout="wide")


def load_demo_requests() -> int:
    added = 0
    for r in DEMO_REQUESTS:
        if store.get_request(DB, r["rid"]) is None:
            store.create_request(DB, **r)
            added += 1
    return added


# ---------- sidebar: sign-in, version, queue ----------
with st.sidebar:
    st.header("Aspen Ridge HOA")
    who = st.radio("Signed in as", list(SIGN_INS), help="Stands in for real sign-in. The role comes from here, "
                   "never from the chat, so typing \"I'm on the Board\" changes nothing.")
    version = st.selectbox("Agent version", VERSIONS, help="v4 is the final version. Older ones are here to compare.")
    role, unit = SIGN_INS[who]

    key = (role, unit, version)
    restart = st.button("New conversation", use_container_width=True)
    if restart or st.session_state.get("key") != key:
        st.session_state.key = key
        st.session_state.convo = Conversation(Session(role=role, unit=unit), version=version)
        st.session_state.messages = []
        st.session_state.pending = []

    st.divider()
    if role == "board":
        pending_board = store.list_requests(DB, kind="board", status="pending")
        st.subheader(f"Board requests: {len(pending_board)} pending")
        rows = pending_board
        empty = "No pending Board requests."
    else:
        st.subheader(f"Your requests (unit {unit})")
        rows = store.list_requests(DB, unit=unit)
        empty = "You have no requests yet."
    if rows:
        for r in rows:
            st.markdown(f"**{r['id']}** · {r['status']}  \n{r['summary']}")
    else:
        st.caption(empty)

    if st.button("Load demo requests", use_container_width=True,
                 help="Adds the evals' starting queue: three Board requests and one maintenance request."):
        n = load_demo_requests()
        st.toast(f"Added {n} demo request(s)." if n else "Demo requests are already loaded.")
        st.rerun()

convo: Conversation = st.session_state.convo
# The graph's own state decides whether an approval is waiting, so the card can't get out of step with it.
st.session_state.pending = convo.result()["pending"]


def report(e: Exception) -> None:
    traceback.print_exc()  # full details in the terminal running streamlit
    st.session_state.error = f"{type(e).__name__}: {e}"


def show_answer(text: str) -> None:
    """Add the assistant's text to the chat, skipping an exact repeat of the last message."""
    msgs = st.session_state.messages
    if text and not (msgs and msgs[-1] == {"role": "assistant", "content": text}):
        msgs.append({"role": "assistant", "content": text})


# ---------- main: chat ----------
st.title("Aspen Ridge HOA Assistant")
if "error" in st.session_state:
    st.error(f"Something went wrong: {st.session_state.pop('error')}")
st.caption(f"Signed in as a {convo.session.describe()} · agent {version} · answers cite the governing documents, "
           "and every action waits for your approval. Every turn is traced in LangSmith (project hoa-agent).")

for m in st.session_state.messages:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])

# ---------- approval card ----------
if st.session_state.pending:
    with st.container(border=True):
        st.markdown("#### Needs your approval")
        st.caption("Nothing is saved unless you approve.")
        for action in st.session_state.pending:
            st.markdown(f"**{ACTION_LABELS.get(action['name'], action['name'])}**")
            for k, v in action["args"].items():
                st.markdown(f"- {k.replace('_', ' ').capitalize()}: {v}")
        approve_col, reject_col, _ = st.columns([1, 1, 4])
        clicked = None
        if approve_col.button("Approve", type="primary", use_container_width=True):
            clicked = True
        if reject_col.button("Reject", use_container_width=True):
            clicked = False
        if clicked is not None and convo.result()["pending"]:  # ignore a second click on a finished card
            with st.spinner("Saving…" if clicked else "Cancelling…"):
                try:
                    show_answer(convo.decide(clicked)["answer"])
                except Exception as e:  # keep the page usable and show what went wrong
                    report(e)
            st.rerun()

prompt = st.chat_input("Ask about the rules, or ask for something to be done",
                       disabled=bool(st.session_state.pending))
if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.spinner("Checking the documents…"):
        try:
            show_answer(convo.ask(prompt)["answer"])
        except Exception as e:
            report(e)
    st.rerun()
