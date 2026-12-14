"""Does the pipeline take the same path on a second pass? Replays both pipelines from the on-disk call cache.

  python scripts/replay_check.py              # full replay of both pipelines (about 25 minutes on a laptop)
  python scripts/replay_check.py --rescore    # replay and score again only the questions whose path changed

Model calls are disabled: every answer must come from runs/<run>/calls/ (the cache of the original run, not part
of the repository). The SQL is executed again, so the repair and escalation decisions are taken again, with the
same 30 s limit. A different decision can only come from execution timing (a query that finished in under 30 s
once and timed out the other time, or the reverse). For every question and stage whose SQL differs from
results/predictions/, the new SQL is scored with birdsql.score.is_correct. Output: results/replay_check.json.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import llm, paths, pipeline, score  # noqa: E402

STAGES = ["A", "B", "B_final", "vote", "final"]


class CacheMiss(RuntimeError):
    pass


def _no_llm(*_a, **_k):
    raise CacheMiss("call not in cache")


def main() -> None:
    llm.complete_text = _no_llm
    out = {"what": "pipeline replayed from the call cache with model calls disabled; SQL executed again (30 s limit)",
           "runs": {}}
    for base in ("haiku", "sonnet"):
        saved = {s: json.loads((paths.RESULTS / "predictions" / f"{base}_all_{s}.json").read_text(encoding="utf-8"))
                 for s in STAGES}
        off = json.loads((paths.RESULTS / f"{base}_all_official_per_question.json").read_text(encoding="utf-8"))
        miss, diff = [], {s: [] for s in STAGES}
        for q in range(500):
            try:
                res = pipeline.solve(base, base, q)
            except CacheMiss:
                miss.append(q)
                continue
            for s in STAGES:
                new = res["sql"].get(s) or ""
                if new != (saved[s].get(str(q)) or ""):
                    diff[s].append({"qid": q, "saved_correct": off["per_question"][s][str(q)] == 1,
                                    "replay_correct": bool(score.is_correct(q, new))})
        changed_q = sorted({d["qid"] for v in diff.values() for d in v} | set(miss))
        delta = {s: sum(d["replay_correct"] - d["saved_correct"] for d in v) for s, v in diff.items()}
        out["runs"][base] = {"questions": 500, "cache_misses": miss,
                             "questions_with_a_different_path": changed_q,
                             "n_questions_with_a_different_path": len(changed_q),
                             "ex_change_points_by_stage": {s: round(100 * d / 500, 2) for s, d in delta.items()},
                             "differences": diff}
        print(base, "different path:", changed_q, "cache misses:", miss, "EX change (questions):", delta, flush=True)
    out["total_questions"] = 1000
    out["total_with_a_different_path"] = sum(r["n_questions_with_a_different_path"] for r in out["runs"].values())
    (paths.RESULTS / "replay_check.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("total", out["total_with_a_different_path"], "of 1000")


def rescore() -> None:
    """Second pass over the questions whose path changed: replay them again and score each stage on its own.

    Scoring has the same 30 s budget as the pipeline, so a verdict in the full replay can itself flip with load.
    The result is stored under "rescore" in results/replay_check.json."""
    llm.complete_text = _no_llm
    f = paths.RESULTS / "replay_check.json"
    out = json.loads(f.read_text(encoding="utf-8"))
    out["rescore"] = {}
    for base, r in out["runs"].items():
        off = json.loads((paths.RESULTS / f"{base}_all_official_per_question.json").read_text(encoding="utf-8"))
        saved = {s: json.loads((paths.RESULTS / "predictions" / f"{base}_all_{s}.json").read_text(encoding="utf-8"))
                 for s in STAGES}
        rows = {}
        for q in r["questions_with_a_different_path"]:
            res = pipeline.solve(base, base, q)
            rows[q] = {s: {"same_sql_as_saved": (res["sql"].get(s) or "") == (saved[s].get(str(q)) or ""),
                           "saved_correct": off["per_question"][s][str(q)] == 1,
                           "replay_correct": bool(score.is_correct(q, res["sql"].get(s)))} for s in STAGES}
        delta = {s: sum(v[s]["replay_correct"] - v[s]["saved_correct"] for v in rows.values()) for s in STAGES}
        out["rescore"][base] = {"per_question": rows, "ex_change_points_by_stage": {s: round(100 * d / 500, 2) for s, d in delta.items()}}
        print(base, "rescore EX change (questions):", delta)
    f.write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    if "--rescore" in sys.argv:
        rescore()
    else:
        main()
