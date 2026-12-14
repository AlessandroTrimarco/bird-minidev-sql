"""Run the 500 reference SQL queries of the 2026 annotation against the SQLite databases from minidev.zip.

The benchmark is only meaningful if every gold query executes (0 errors) on the databases we use.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import data, execute, paths  # noqa: E402


def main() -> None:
    errors, empty, slow = [], [], []
    total_s = 0.0
    for r in data.questions():
        res = execute.run(r["SQL"], r["db_id"], timeout=60)
        total_s += res.seconds
        if not res.ok:
            errors.append((r["question_id"], res.error))
        elif not res.rows:
            empty.append(r["question_id"])
        if res.seconds > 5:
            slow.append((r["question_id"], round(res.seconds, 1)))
    report = {"queries": 500, "errors": len(errors), "error_ids": errors, "empty_results": len(empty),
              "empty_ids": empty, "slow_over_5s": slow, "total_seconds": round(total_s, 1)}
    paths.RESULTS.mkdir(exist_ok=True)
    (paths.RESULTS / "gold_check.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items()}, indent=1)[:3000])
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
