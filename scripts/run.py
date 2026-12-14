"""Run the pipeline on the pilot (50) or all 500 questions. Resumable: model calls are cached under runs/<run>/.

  python scripts/run.py --base haiku --ids pilot
  python scripts/run.py --base haiku --ids all
  python scripts/run.py --base sonnet --ids all --stages A          # fixed-prompt baseline only
  python scripts/run.py --base sonnet --ids 0,1,2 --stages A --effort high   # reproduction check, own run dir
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import data, llm, paths, pipeline  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", choices=["haiku", "sonnet"], required=True)
    ap.add_argument("--ids", default="pilot", help="pilot | all | comma-separated ids")
    ap.add_argument("--stages", default="A,B,repair,cascade")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--redo", action="store_true", help="re-solve questions that already have a complete record")
    ap.add_argument("--effort", default=None, help="claude -p --effort (default: Claude Code's default); own run dir")
    a = ap.parse_args()
    run = f"{a.base}" + (f"_effort_{a.effort}" if a.effort else "")
    pipeline.EFFORT = a.effort
    ids = data.pilot_ids() if a.ids == "pilot" else list(range(500)) if a.ids == "all" else [int(x) for x in a.ids.split(",")]
    stages = tuple(a.stages.split(","))
    rdir = paths.RUNS / run
    rdir.mkdir(parents=True, exist_ok=True)
    llm.LEDGER = rdir / "ledger.jsonl"
    outf = rdir / "questions.jsonl"
    t0 = time.time()
    done = 0
    # Question-level resume: a question whose last record is complete (every stage, no failed call) is kept as
    # is, so each answer chain comes from one solve() and an interrupted run never re-asks finished questions.
    finished = {}
    if outf.exists() and not a.redo:
        for line in outf.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            ok = r.get("stages") == list(stages) and not any(c.get("error") for c in r["calls"])
            ok = ok and ("final" in r["sql"] if "cascade" in stages else True)
            if ok:
                finished[r["qid"]] = r
            else:
                finished.pop(r["qid"], None)
    todo = [i for i in ids if i not in finished]
    print(f"{len(ids) - len(todo)} questions already complete, {len(todo)} to solve", flush=True)
    ids_all, ids = ids, todo

    def job(qid):
        while not pipeline.load_ok():
            time.sleep(60)
        return pipeline.solve(run, a.base, qid, stages)

    results = {}
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(job, i): i for i in ids}
        for f in as_completed(futs):
            r = f.result()
            r["stages"] = list(stages)
            results[r["qid"]] = r
            done += 1
            new_calls = sum(not c["cached"] for c in r["calls"])
            print(f"[{done}/{len(ids)}] q{r['qid']} new_calls={new_calls} esc={r.get('escalated_to')} "
                  f"elapsed={int(time.time() - t0)}s", flush=True)
            with outf.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    secs = int(time.time() - t0)
    with (rdir / "sessions.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ids": a.ids if a.ids in ("pilot", "all") else ids_all, "stages": list(stages), "questions": len(ids),
                             "new_calls": sum(not c["cached"] for r in results.values() for c in r["calls"]),
                             "wall_seconds": secs, "start": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t0))}) + "\n")
    print(f"done {len(ids)} questions in {secs}s")


if __name__ == "__main__":
    main()
