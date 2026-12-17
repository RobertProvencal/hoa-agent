"""Create the LangSmith dataset from evals/dataset.py, or add new cases to it.

    python -m evals.upload_dataset   # creates the dataset, adds new cases, updates edited ones

Examples are never deleted: deleting the dataset would also delete its
experiments, which are the before-and-after evidence. An edited case is
updated in place; LangSmith keeps the old version, and earlier experiments
stay tied to the version they ran against.
"""

from __future__ import annotations

from dotenv import load_dotenv
from langsmith import Client

from evals.dataset import CASES

DATASET_NAME = "hoa-agent-evals"


def to_example(c: dict) -> dict:
    return {"inputs": c["inputs"], "outputs": c["outputs"],
            "metadata": {"case_id": c["id"], "group": c["outputs"]["group"]}}


def main() -> None:
    load_dotenv()
    client = Client()
    if client.has_dataset(dataset_name=DATASET_NAME):
        dataset = client.read_dataset(dataset_name=DATASET_NAME)
        existing = {(ex.metadata or {}).get("case_id"): ex for ex in client.list_examples(dataset_id=dataset.id)}
        new = [c for c in CASES if c["id"] not in existing]
        changed = [c for c in CASES if c["id"] in existing
                   and (existing[c["id"]].inputs != c["inputs"] or existing[c["id"]].outputs != c["outputs"])]
        if new:
            client.create_examples(dataset_id=dataset.id, examples=[to_example(c) for c in new])
            print(f"Added {len(new)} new case(s): {', '.join(c['id'] for c in new)}")
        for c in changed:
            client.update_example(existing[c["id"]].id, inputs=c["inputs"], outputs=c["outputs"],
                                  metadata=to_example(c)["metadata"])
        if changed:
            print(f"Updated {len(changed)} edited case(s): {', '.join(c['id'] for c in changed)}")
        if not new and not changed:
            print(f"'{DATASET_NAME}' already matches all {len(CASES)} cases.")
        return

    dataset = client.create_dataset(
        dataset_name=DATASET_NAME,
        description="Aspen Ridge HOA assistant: resident and board cases, normal, edge and failure.",
    )
    client.create_examples(dataset_id=dataset.id, examples=[to_example(c) for c in CASES])
    print(f"Created '{DATASET_NAME}' with {len(CASES)} examples.")


if __name__ == "__main__":
    main()
