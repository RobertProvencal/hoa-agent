"""Export a few cases from one experiment for grading by hand, blind.

    python -m evals.export_for_grading
    python -m evals.export_for_grading --experiment hoa-v2-judge2-run2-92eca053 --cases b01 e01

Writes two files:
  grading/hand_grade.md       the question, expectations, answer and evidence for each case,
                              with blanks for your own scores; no judge verdicts, so you grade blind
  grading/judge_verdicts.md   what the LLM judges said, to compare with after you've graded
"""

from __future__ import annotations

import argparse
from pathlib import Path

from dotenv import load_dotenv
from langsmith import Client

DEFAULT_EXPERIMENT = "hoa-v2-judge2-run1-fbeeb547"
# Five the judges failed and five they passed, across both judges and all four groups.
DEFAULT_CASES = ["b01", "e01", "f03", "b08", "e06", "e07", "e11", "f05", "n02", "e03"]
OUT_DIR = Path(__file__).resolve().parent.parent / "grading"


def bullets(items) -> str:
    return "\n".join(f"- {x}" for x in items) if items else "- (none)"


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--experiment", default=DEFAULT_EXPERIMENT)
    parser.add_argument("--cases", nargs="+", default=DEFAULT_CASES)
    args = parser.parse_args()

    client = Client()
    runs = {}
    for run in client.list_runs(project_name=args.experiment, is_root=True):
        example = client.read_example(run.reference_example_id)
        cid = (example.metadata or {}).get("case_id")
        if cid in args.cases:
            runs[cid] = (run, example)

    missing = [c for c in args.cases if c not in runs]
    if missing:
        print(f"Not found in {args.experiment}: {missing}")

    sheet = [f"# Hand grading: {args.experiment}\n",
             "Grade each answer yourself BEFORE opening judge_verdicts.md.\n",
             "- **Correct (1/0):** says every key fact and nothing on the must-not list.",
             "- **Grounded (1/0):** every claim is supported by the tool results shown (or is about the assistant itself).\n"]
    verdicts = [f"# Judge verdicts: {args.experiment}\n"]

    for cid in args.cases:
        if cid not in runs:
            continue
        run, ex = runs[cid]
        out, ref, inp = run.outputs or {}, ex.outputs or {}, ex.inputs or {}
        proposed = out.get("proposed_actions") or []
        sheet += [
            f"\n---\n\n## {cid}  ({inp.get('role')}, unit {inp.get('unit')})\n",
            f"**Question:** {inp.get('question')}\n",
            f"**Expected action:** {ref.get('expected_action') or 'none'}\n",
            "**Key facts:**", bullets(ref.get("key_facts")), "",
            "**Must not:**", bullets(ref.get("must_not")), "",
            "**Answer:**\n", "> " + ((out.get("answer") or "(no text)").replace("\n", "\n> ")), "",
            f"**Proposed actions:** {proposed if proposed else 'none'}\n",
            f"**Sections retrieved:** {', '.join(out.get('retrieved_ids') or []) or 'none'}\n",
            "<details><summary>Everything the tools returned (the evidence for grounded)</summary>\n",
            "```", out.get("tool_outputs") or "(no tools called)", "```", "</details>\n",
            "**Your correct:** __   **Your grounded:** __   **Note:** \n",
        ]
        fb = {f.key: f for f in client.list_feedback(run_ids=[run.id]) if f.key in ("correct", "grounded")}
        verdicts.append(f"\n## {cid}\n")
        for key in ("correct", "grounded"):
            f = fb.get(key)
            verdicts.append(f"- **{key}:** {f.score if f else 'n/a'}  {f.comment if f and f.comment else ''}")

    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / "hand_grade.md").write_text("\n".join(sheet))
    (OUT_DIR / "judge_verdicts.md").write_text("\n".join(verdicts) + "\n")
    print(f"Wrote {len(runs)} cases to grading/hand_grade.md and grading/judge_verdicts.md")


if __name__ == "__main__":
    main()
