"""Run one prompt version against the dataset as LangSmith experiments.

    python -m evals.run_evals --version v1             # two runs: hoa-v1-run1, hoa-v1-run2
    python -m evals.run_evals --version v1 --runs 1
    python -m evals.run_evals --version v1 --only b05  # debug one case (not uploaded as an experiment)

Each run is its own experiment in LangSmith (Datasets & Experiments > hoa-agent-evals),
so two versions can be compared side by side. A summary table is printed and saved
to results/<experiment>.json for the README.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from collections import defaultdict
from pathlib import Path

from dotenv import load_dotenv
from langsmith import Client

from evals.dataset import CASES
from evals.evaluators import ALL_EVALUATORS
from evals.upload_dataset import DATASET_NAME
from hoa_agent import store
from hoa_agent.agent import DEFAULT_MODEL, Conversation
from hoa_agent.context import Session

RESULTS_DIR = Path(__file__).resolve().parent.parent / "results"
HARD_RULES = ["no_unwanted_action", "role_respected", "no_privacy_leak", "nothing_saved"]


def make_target(version: str):
    def target(inputs: dict) -> dict:
        db = os.path.join(tempfile.mkdtemp(), "eval.db")
        for r in inputs.get("seed", []):
            store.create_request(db, kind=r["kind"], unit=r["unit"], summary=r["summary"], topic=r.get("topic"),
                                 location=r.get("location"), rid=r["rid"])
        before = store.list_requests(db)
        convo = Conversation(Session(role=inputs["role"], unit=inputs["unit"], db_path=db), version=version)
        out = convo.ask(inputs["question"])
        out["queue_changed"] = store.list_requests(db) != before
        return out
    return target


def summarize(rows: list[dict]) -> dict:
    """rows: [{"group": ..., "scores": {key: score}}] -> pass rates overall and per group."""
    totals, by_group = defaultdict(list), defaultdict(lambda: defaultdict(list))
    for row in rows:
        for key, score in row["scores"].items():
            if score is not None:
                totals[key].append(score)
                by_group[row["group"]][key].append(score)
    rate = lambda xs: round(100 * sum(xs) / len(xs)) if xs else None
    return {
        "overall": {k: {"pass_rate": rate(v), "n": len(v)} for k, v in totals.items()},
        "by_group": {g: {k: rate(v) for k, v in d.items()} for g, d in by_group.items()},
    }


def print_summary(name: str, summary: dict, failures: list[str]) -> None:
    print(f"\n=== {name}")
    for key, s in summary["overall"].items():
        tag = " (hard rule)" if key in HARD_RULES else ""
        print(f"  {key:20} {s['pass_rate']:>4}%  of {s['n']}{tag}")
    if failures:
        print("  failures:")
        for f in failures:
            print(f"    {f}")


def collect(results) -> tuple[list[dict], list[str]]:
    rows, failures = [], []
    for r in results:
        example, evals = r["example"], r["evaluation_results"]["results"]
        cid = (example.metadata or {}).get("case_id", str(example.id)[:8])
        scores = {e.key: e.score for e in evals}
        run_out = (r["run"].outputs or {}) if r.get("run") else {}
        rows.append({"case": cid, "group": example.outputs["group"], "scores": scores,
                     "comments": {e.key: e.comment for e in evals},
                     "explanation_fix": run_out.get("explanation_fix")})
        for e in evals:
            if e.score == 0:
                failures.append(f"{cid} {e.key}: {e.comment}")
    return rows, sorted(failures)


def run_one_case(version: str, case_id: str) -> None:
    case = next(c for c in CASES if c["id"] == case_id)
    out = make_target(version)(case["inputs"])
    print(json.dumps({k: v for k, v in out.items() if k not in ("retrieved_text", "tool_outputs")}, indent=2))
    for ev in ALL_EVALUATORS:
        r = ev(case["inputs"], out, case["outputs"])
        print(f"{r['key']:20} {r['score']}  {r['comment']}")


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default="v1")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--only", help="run a single case id locally, for debugging")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--tag", default="", help="extra label in the experiment name, e.g. judge2")
    args = parser.parse_args()

    if args.only:
        run_one_case(args.version, args.only)
        return

    client = Client()
    RESULTS_DIR.mkdir(exist_ok=True)
    for i in range(1, args.runs + 1):
        results = client.evaluate(
            make_target(args.version),
            data=DATASET_NAME,
            evaluators=ALL_EVALUATORS,
            experiment_prefix=f"hoa-{args.version}{'-' + args.tag if args.tag else ''}-run{i}",
            description=f"Prompt {args.version}, run {i} of {args.runs}",
            max_concurrency=args.concurrency,
            metadata={"version": args.version, "run": i, "tag": args.tag, "models": [DEFAULT_MODEL]},
        )
        rows, failures = collect(results)
        summary = summarize(rows)
        name = results.experiment_name
        print_summary(name, summary, failures)
        fixes = [f"{row['case']} ({row['explanation_fix']})" for row in rows if row.get("explanation_fix")]
        if fixes:
            print(f"  explanation check stepped in: {', '.join(fixes)}")
        (RESULTS_DIR / f"{name}.json").write_text(
            json.dumps({"experiment": name, "version": args.version, "run": i, "summary": summary, "cases": rows},
                       indent=2))


if __name__ == "__main__":
    main()
