"""Talk to the assistant in your terminal.

    python chat.py                      # resident of unit 14B
    python chat.py --role board --unit 3
    python chat.py --version v2

Actions pause for your approval. Requests are saved in data/requests.db,
the same queue the web page uses.
"""

from __future__ import annotations

import argparse

from hoa_agent.agent import Conversation
from hoa_agent.context import Session


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", choices=["resident", "board"], default="resident")
    parser.add_argument("--unit", default="14B")
    parser.add_argument("--version", default="v1")
    args = parser.parse_args()

    convo = Conversation(Session(role=args.role, unit=args.unit), version=args.version)
    print(f"Aspen Ridge assistant ({convo.session.describe()}). Type 'quit' to exit.\n")

    while True:
        text = input("You: ").strip()
        if text.lower() in {"quit", "exit"}:
            break
        if not text:
            continue
        result = convo.ask(text)
        while result["pending"]:
            if result["answer"]:
                print(f"\nAssistant: {result['answer']}\n")
            for action in result["pending"]:
                print(f"Proposed action: {action['name']}")
                for k, v in action["args"].items():
                    print(f"  {k}: {v}")
            approve = input("Approve? [y/N]: ").strip().lower() == "y"
            result = convo.decide(approve)
        print(f"\nAssistant: {result['answer']}\n")


if __name__ == "__main__":
    main()
