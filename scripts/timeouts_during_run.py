"""Which predicted queries hit the 30 s execution limit during the full runs, from the run records
(runs/<run>/questions.jsonl, not in the repository).

  python scripts/timeouts_during_run.py

For each pipeline and stage, lists the questions whose query was stopped by the 30 s limit when the pipeline
executed it, with the official per-question verdict of that stage (scripts/official_per_question.py) next to it.
No query is executed again. Output: results/timeouts_during_run.json.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import paths  # noqa: E402

STAGES = ("A", "B", "A_final", "B_final")


def main() -> None:
    out = {"what": "queries stopped by the 30 s execution limit while the pipeline ran (run records, no re-execution)",
           "limit_seconds": 30, "runs": {}}
    for base in ("haiku", "sonnet"):
        recs = {}
        for line in (paths.RUNS / base / "questions.jsonl").read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            recs[r["qid"]] = r  # the last record of each question is the final one
        off = json.loads((paths.RESULTS / f"{base}_all_official_per_question.json").read_text(encoding="utf-8"))
        run = {}
        for s in STAGES:
            ids = sorted(q for q, r in recs.items() if (r.get("exec", {}).get(s) or {}).get("error") == "timeout")
            entry = {"n": len(ids), "ids": ids}
            if s in off["per_question"]:
                entry["official_verdict_correct"] = sum(off["per_question"][s][str(q)] for q in ids)
            run[s] = entry
        out["runs"][base] = run
        print(base, {s: v["n"] for s, v in run.items()})
    (paths.RESULTS / "timeouts_during_run.json").write_text(json.dumps(out, indent=1), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
