"""Model seconds per question, per stage, from the call ledgers (runs/<run>/ledger.jsonl, not in the repository).

  python scripts/seconds_per_question.py

The pipeline is sequential, so the model time of a question is the sum of the claude -p process seconds of the
calls its answer needed (same call sets as the calls-per-question column: A; B; B + B_repair; A + A_repair +
B + B_repair; every call for the final stage). Only ledger entries written after slot waiting was logged
separately measure pure process time, so the mean is taken over the questions whose calls all have such an
entry; the coverage is reported. SQL execution time is not included. Output: results/seconds_per_question.json.
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import paths  # noqa: E402

NEED = {"A": {"A"}, "B": {"B"}, "B_final": {"B", "B_repair"}, "vote": {"A", "A_repair", "B", "B_repair"}, "final": None}


def main() -> None:
    out = {"what": "mean claude -p process seconds per question for the calls each stage needs (SQL execution not included)",
           "runs": {}}
    for base in ("haiku", "sonnet"):
        led = {}
        for line in (paths.RUNS / base / "ledger.jsonl").read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if e["ok"]:
                led[e["tag"]] = e  # the last successful attempt of each call is the one the cache holds
        recs = {}
        for line in (paths.RUNS / base / "questions.jsonl").read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            recs[r["qid"]] = r  # the last record of each question is the final one
        per_stage = {s: [] for s in NEED}
        covered = 0
        for q, r in sorted(recs.items()):
            secs = {}
            clean = True
            for c in r["calls"]:
                e = led.get(f"{base}:{q}:{c['stage']}")
                if not e or "slot_wait_seconds" not in e:
                    clean = False
                    break
                secs[c["stage"]] = e["seconds"]
            if not clean:
                continue
            covered += 1
            for s, need in NEED.items():
                per_stage[s].append(sum(v for k, v in secs.items() if need is None or k in need))
        out["runs"][base] = {
            "questions": len(recs), "questions_with_clean_timing": covered,
            "mean_seconds": {s: round(statistics.mean(v), 1) for s, v in per_stage.items()},
            "median_seconds": {s: round(statistics.median(v), 1) for s, v in per_stage.items()}}
        print(base, out["runs"][base])
    # Whole study: every claude -p process in the three ledgers (both pipelines with the pilot and redone questions,
    # and the effort check), and active wall time = sum of gaps between consecutive calls, each capped at 5 minutes.
    from datetime import datetime
    ts = []
    for run in ("haiku", "sonnet", "sonnet_effort_high"):
        f = paths.RUNS / run / "ledger.jsonl"
        if f.exists():
            ts += [datetime.fromisoformat(json.loads(l)["t"]) for l in f.read_text(encoding="utf-8").splitlines()]
    ts.sort()
    # The same-configuration rerun (scripts/repeat_check.py --generate) wrote no ledger; its calls are counted from
    # results/repeat_check_sql.json and are not part of the active wall time.
    rep = paths.RESULTS / "repeat_check_sql.json"
    n_rep = len(json.loads(rep.read_text(encoding="utf-8"))) if rep.exists() else 0
    out["study"] = {"claude_processes": len(ts),
                    "active_wall_hours": round(sum(min((b - a).total_seconds(), 300) for a, b in zip(ts, ts[1:])) / 3600, 1),
                    "repeat_check_calls": n_rep,
                    "claude_processes_including_repeat_check": len(ts) + n_rep}
    print("study", out["study"])
    (paths.RESULTS / "seconds_per_question.json").write_text(json.dumps(out, indent=1), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
