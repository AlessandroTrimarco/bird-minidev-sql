"""Strict EX, as the official evaluation_ex.py computes it: set(pred_rows) == set(gold_rows), and a failed or
timed-out prediction scores 0. Like the official script, the predicted query and the gold query share one
30-second budget (the official code runs both inside a single func_timeout(30)), so a correct but very slow
prediction can flip with machine load in both scorers. Used for per-question and per-difficulty breakdowns; every
aggregate we publish is also re-scored with the unmodified official script (scripts/score_official.py).
"""
from __future__ import annotations

from functools import lru_cache

from . import data, execute

META_TIMEOUT = 30.0  # run_evaluation.sh: --meta_time_out 30.0


@lru_cache(maxsize=None)
def _gold(qid: int) -> execute.ExecResult:
    r = data.questions()[qid]
    res = execute.run(r["SQL"], r["db_id"], timeout=120, max_rows=10_000_000)
    assert res.ok, (qid, res.error)
    return res


def gold_key(qid: int) -> frozenset:
    return _gold(qid).key


def is_correct(qid: int, sql: str | None, res: execute.ExecResult | None = None) -> bool:
    if not sql or not sql.strip():
        return False
    db = data.questions()[qid]["db_id"]
    if res is None or res.truncated:
        budget = max(1.0, META_TIMEOUT - _gold(qid).seconds)
        res = execute.run(sql, db, timeout=budget, max_rows=10_000_000)
    return res.ok and res.key == gold_key(qid)


def summarize(correct: dict[int, bool]) -> dict:
    qs = {r["question_id"]: r for r in data.questions()}
    out = {"n": len(correct), "ex": round(100 * sum(correct.values()) / max(1, len(correct)), 2)}
    for d in ("simple", "moderate", "challenging"):
        ids = [q for q in correct if qs[q]["difficulty"] == d]
        out[d] = {"n": len(ids), "ex": round(100 * sum(correct[q] for q in ids) / len(ids), 2) if ids else None}
    return out
