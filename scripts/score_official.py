"""Score a predictions file with the UNMODIFIED official BIRD Mini-Dev evaluation_ex.py.

Usage: python scripts/score_official.py results/predictions/<system>.json [--ids pilot]

The predictions file maps question_id -> SQL. We render it into the official input format
("SQL\\t----- bird -----\\tdb_id", keys in question order), write the 2026 gold file in the official
"SQL\\tdb_id" format, and call evaluation_ex.py with the run_evaluation.sh settings
(meta_time_out=30). Only num_cpus differs (4 instead of 16: machine limit; it does not change scores).
For a subset (the pilot) the gold and difficulty files are restricted to the same ids.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import data, paths  # noqa: E402


def score(pred: dict[int, str], ids: list[int] | None = None, label: str = "run", metric: str = "ex") -> dict:
    """metric: "ex" (evaluation_ex.py) or "f1" (evaluation_f1.py, Soft-F1)."""
    qs = data.questions()
    ids = ids or [r["question_id"] for r in qs]
    work = paths.RUNS / "official_eval" / label
    work.mkdir(parents=True, exist_ok=True)
    gold = work / "gold.sql"
    diff = work / "diff.jsonl"
    predf = work / "predict.json"
    gold.write_text("".join(f"{qs[i]['SQL'].replace(chr(10), ' ')}\t{qs[i]['db_id']}\n" for i in ids), encoding="utf-8")
    diff.write_text("".join(json.dumps({k: qs[i][k] for k in ("question_id", "db_id", "difficulty")}) + "\n" for i in ids),
                    encoding="utf-8")
    predf.write_text(json.dumps({str(i): f"{pred.get(i) or ' '}\t----- bird -----\t{qs[i]['db_id']}" for i in ids},
                                indent=1), encoding="utf-8")
    log = work / f"eval_{metric}.txt"
    if log.exists():
        log.unlink()
    evald = paths.OFFICIAL / "evaluation"
    script = {"ex": "evaluation_ex.py", "f1": "evaluation_f1.py"}[metric]
    cmd = [sys.executable, "-u", script, "--db_root_path", str(paths.DB_ROOT) + os.sep,
           "--predicted_sql_path", str(predf), "--ground_truth_path", str(gold), "--num_cpus", "4",
           "--output_log_path", str(log), "--diff_json_path", str(diff), "--meta_time_out", "30.0",
           "--sql_dialect", "SQLite"]
    env = {**os.environ, "PYTHONUTF8": "1"}
    r = subprocess.run(cmd, cwd=evald, capture_output=True, text=True, encoding="utf8", env=env)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-2000:])
    name = {"ex": "EX", "f1": "Soft-F1"}[metric]
    m = re.search(r"count\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+).*?" + re.escape(name) + r"\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", r.stdout, re.S)
    if not m:
        raise RuntimeError("could not parse official output:\n" + r.stdout[-2000:])
    c = list(map(int, m.group(1, 2, 3, 4)))
    e = list(map(float, m.group(5, 6, 7, 8)))
    return {f"official_{metric}": e[3], "simple": e[0], "moderate": e[1], "challenging": e[2],
            "counts": {"simple": c[0], "moderate": c[1], "challenging": c[2], "total": c[3]}, "raw": r.stdout.strip()[-900:]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("predictions")
    ap.add_argument("--ids", default="all", help="all | pilot")
    ap.add_argument("--metric", default="ex", choices=["ex", "f1"])
    a = ap.parse_args()
    pred = {int(k): v for k, v in json.loads(Path(a.predictions).read_text(encoding="utf-8")).items()}
    ids = data.pilot_ids() if a.ids == "pilot" else None
    out = score(pred, ids, label=Path(a.predictions).stem + ("_pilot" if a.ids == "pilot" else ""),
                metric=a.metric)
    print(out["raw"])
    print(json.dumps({k: v for k, v in out.items() if k != "raw"}))


if __name__ == "__main__":
    main()
