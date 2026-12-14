"""Per-question verdicts from the official BIRD scorer, one query at a time.

The official evaluation_ex.py only prints aggregates, and it runs queries in a process pool. On a laptop, a few
correct but slow queries (20-35 s) then cross the 30 s limit on one run and not on the next, so the aggregate
moves by about a point between identical runs. Here every (question, SQL) pair goes through the official
`execute_model()` imported unmodified from evaluation_ex.py (same func_timeout of 30 s around predicted + gold
query, same set comparison), sequentially. A timed-out query keeps running in its thread (func_timeout cannot
interrupt SQLite), so after a timeout the worker process is restarted and nothing is left competing for the CPU.

  python scripts/official_per_question.py --run haiku         # all stages of results/predictions/haiku_all_*.json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import data, paths  # noqa: E402

STAGES = ["A", "B", "B_final", "vote", "final"]
META_TIME_OUT = 30.0

WORKER = r"""
import json, os, sys
sys.path.insert(0, os.getcwd())
from evaluation_ex import execute_model   # official, unmodified
for line in sys.stdin:
    t = json.loads(line)
    r = execute_model(t["pred"], t["gold"], t["db"], t["i"], t["timeout"], "SQLite")
    sys.stdout.write(json.dumps({"i": t["i"], "res": r["res"]}) + "\n")
    sys.stdout.flush()
    if r["res"] == 0:
        os._exit(0)   # a timed-out query may still be running in a thread: start a clean process
"""


def verdicts(tasks: list[dict]) -> dict[int, int]:
    """tasks: {i, pred, gold, db}. Returns i -> 0/1 from the official execute_model."""
    out: dict[int, int] = {}
    todo = list(tasks)
    evald = paths.OFFICIAL / "evaluation"
    env = {**os.environ, "PYTHONUTF8": "1"}
    while todo:
        payload = "".join(json.dumps({**t, "timeout": META_TIME_OUT}) + "\n" for t in todo)
        try:
            r = subprocess.run([sys.executable, "-c", WORKER], input=payload, capture_output=True, text=True,
                               encoding="utf8", cwd=evald, env=env, timeout=60 + 40 * len(todo))
            lines = r.stdout.splitlines()
        except subprocess.TimeoutExpired as e:  # should not happen; count the stuck item as a failure
            lines = (e.stdout or b"").decode("utf8", "replace").splitlines() if isinstance(e.stdout, bytes) else (e.stdout or "").splitlines()
        got = [json.loads(l) for l in lines if l.strip()]
        for g in got:
            out[g["i"]] = g["res"]
        if not got:  # worker died before answering the first task: score it 0 (as the official pool would)
            out[todo[0]["i"]] = 0
        todo = [t for t in todo if t["i"] not in out]
    return out


def score_run(run: str, ids: list[int] | None = None, label: str = "all") -> dict:
    qs = data.questions()
    ids = ids or list(range(500))
    preds = {s: json.loads((paths.RESULTS / "predictions" / f"{run}_{label}_{s}.json").read_text(encoding="utf-8"))
             for s in STAGES if (paths.RESULTS / "predictions" / f"{run}_{label}_{s}.json").exists()}
    uniq: dict[tuple[int, str], int] = {}
    tasks = []
    for s, p in preds.items():
        for i in ids:
            sql = (p.get(str(i)) or " ").strip() or " "
            if (i, sql) not in uniq:
                uniq[(i, sql)] = len(tasks)
                tasks.append({"i": len(tasks), "pred": sql, "gold": qs[i]["SQL"],
                              "db": str(paths.db_path(qs[i]["db_id"]))})
    res = verdicts(tasks)
    per_q = {s: {i: res[uniq[(i, (p.get(str(i)) or " ").strip() or " ")]] for i in ids} for s, p in preds.items()}
    return {"per_question": per_q, "unique_queries": len(tasks),
            "ex": {s: round(100 * sum(v.values()) / len(v), 2) for s, v in per_q.items()}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--ids", default="all", help="all | pilot")
    a = ap.parse_args()
    ids = data.pilot_ids() if a.ids == "pilot" else None
    out = score_run(a.run, ids, a.ids)
    f = paths.RESULTS / f"{a.run}_{a.ids}_official_per_question.json"
    f.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out["ex"]), out["unique_queries"], "unique queries")


if __name__ == "__main__":
    main()
