"""Create (or replace) the LangSmith dataset from evals/dataset.py.

    python -m evals.upload_dataset            # create it if missing
    python -m evals.upload_dataset --replace  # delete and recreate it after editing cases
"""

from __future__ import annotations

import argparse

from dotenv import load_dotenv
from langsmith import Client

from evals.dataset import CASES

DATASET_NAME = "hoa-agent-evals"


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()

    client = Client()
    if client.has_dataset(dataset_name=DATASET_NAME):
        if not args.replace:
            print(f"Dataset '{DATASET_NAME}' already exists. Use --replace to recreate it.")
            return
        client.delete_dataset(dataset_name=DATASET_NAME)

    dataset = client.create_dataset(
        dataset_name=DATASET_NAME,
        description="Aspen Ridge HOA assistant: resident and board cases, normal, edge and failure.",
    )
    client.create_examples(
        dataset_id=dataset.id,
        examples=[
            {"inputs": c["inputs"], "outputs": c["outputs"], "metadata": {"case_id": c["id"], "group": c["outputs"]["group"]}}
            for c in CASES
        ],
    )
    print(f"Created '{DATASET_NAME}' with {len(CASES)} examples.")


if __name__ == "__main__":
    main()
