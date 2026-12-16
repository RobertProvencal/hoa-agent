"""Create the LangSmith dataset from evals/dataset.py, or add new cases to it.

    python -m evals.upload_dataset   # creates the dataset, or adds only the cases not already in it

Existing examples are never deleted: deleting the dataset would also delete
its experiments, which are the before-and-after evidence. To change an
existing case, edit it in the LangSmith UI or give it a new id.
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
        existing = {(ex.metadata or {}).get("case_id") for ex in client.list_examples(dataset_id=dataset.id)}
        new = [c for c in CASES if c["id"] not in existing]
        if not new:
            print(f"'{DATASET_NAME}' already has all {len(CASES)} cases.")
            return
        client.create_examples(dataset_id=dataset.id, examples=[to_example(c) for c in new])
        print(f"Added {len(new)} new case(s) to '{DATASET_NAME}': {', '.join(c['id'] for c in new)}")
        return

    dataset = client.create_dataset(
        dataset_name=DATASET_NAME,
        description="Aspen Ridge HOA assistant: resident and board cases, normal, edge and failure.",
    )
    client.create_examples(dataset_id=dataset.id, examples=[to_example(c) for c in CASES])
    print(f"Created '{DATASET_NAME}' with {len(CASES)} examples.")


if __name__ == "__main__":
    main()
