# Aspen Ridge HOA Assistant

An agent a homeowners association could trust to take actions: it answers residents' and board members' questions from the governing documents with citations, and it can submit maintenance requests, put a resident's request on the Board's agenda, and record a Board decision. Every action waits for the signed-in person's approval, and Board-only actions are enforced in code, not in the prompt.

Built with LangChain `create_agent` (LangGraph), Claude, and LangSmith for traces and evaluations. Aspen Ridge and all its documents are fictional.

> Work in progress: the evaluation results, failures and trade-offs sections are filled in from real runs.

## Setup

Python 3.11 or newer.

```bash
git clone <this repo> && cd hoa-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # then open .env and paste your own keys
```

## Try it

```bash
python smoke_test.py                      # checks keys, tools, roles and approvals
python chat.py                            # chat as a resident of unit 14B
python chat.py --role board --unit 3      # chat as a board member
```

## Project layout

```
docs/          fictional governing documents (the retrieval corpus), one citable section per "## [ID]" heading
data/          fine schedule; requests.db is created at run time
prompts/       versioned system prompts (v1, v2, ...)
hoa_agent/     retrieval, tools, request store, session context, agent
chat.py        terminal chat
smoke_test.py  end-to-end check of the setup
```
