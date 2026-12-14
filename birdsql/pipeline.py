"""Execution-verified cascade.

Per question:
  A  = official fixed prompt (the baseline), base model
  B  = our enriched prompt (schema linking without an LLM), base model
  A', B' = one repair round each if execution errors, returns no rows, or returns only NULLs
  vote: if A' and B' return the same set of rows (what EX compares) -> accept
  else escalate: an arbiter (one model up) sees both candidates with their results and writes the final
  query; for the Haiku base, if Sonnet's result matches neither candidate, Opus decides among the three.
Every model call is cached on disk, so a run can be stopped and resumed.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

from . import data, execute, llm, paths, prompts

MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}
LADDER = {"haiku": ["sonnet", "opus"], "sonnet": ["opus"]}
EFFORT: str | None = None  # None = Claude Code's default; set by scripts/run.py --effort (reproduction checks)


def _run_dir(run: str):
    d = paths.RUNS / run / "calls"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cached_call(run: str, qid: int, stage: str, model_key: str, prompt: str, system: str) -> dict:
    f = _run_dir(run) / f"{qid:03d}_{stage}.json"
    key = model_key + (f"@{EFFORT}" if EFFORT else "")  # default effort keeps the original cache keys
    h = hashlib.sha256((key + "\n" + system + "\n" + prompt).encode()).hexdigest()[:16]
    if f.exists():
        rec = json.loads(f.read_text(encoding="utf-8"))
        if rec.get("prompt_sha") == h:
            rec["cached"] = True
            return rec
    t0 = time.monotonic()
    try:
        text = llm.complete_text(prompt, MODELS[model_key], system=system, effort=EFFORT, tag=f"{run}:{qid}:{stage}")
        err = ""
    except llm.LLMError as e:
        text, err = "", str(e)
    rec = {"qid": qid, "stage": stage, "model": MODELS[model_key], "prompt_sha": h, "seconds": round(time.monotonic() - t0, 2),
           "text": text, "sql": prompts.extract_sql(text), "error": err}
    if not err:
        f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    rec["cached"] = False
    return rec


def _exec(sql: str, db: str) -> execute.ExecResult:
    if not sql:
        return execute.ExecResult(False, error="no SQL in the answer")
    return execute.run(sql, db, timeout=30, max_rows=100_000)


def _problem(res: execute.ExecResult) -> str | None:
    if not res.ok:
        return f"it failed with: {res.error}"
    if not res.rows:
        return "it returned 0 rows, although the question expects an answer."
    if all(all(v is None for v in row) for row in res.rows):
        return "it returned only NULL values."
    return None


def _summ(res: execute.ExecResult) -> dict:
    return {"ok": res.ok, "rows": len(res.rows), "error": res.error[:200]}


def solve(run: str, base: str, qid: int, stages: tuple[str, ...] = ("A", "B", "repair", "cascade")) -> dict:
    q = data.questions()[qid]
    db = q["db_id"]
    out = {"qid": qid, "db_id": db, "difficulty": q["difficulty"], "base": base, "calls": [], "sql": {}, "exec": {}}

    def call(stage, model_key, prompt, system):
        rec = _cached_call(run, qid, stage, model_key, prompt, system)
        out["calls"].append({"stage": stage, "model": rec["model"], "seconds": rec["seconds"], "cached": rec["cached"],
                             "error": rec["error"]})
        return rec["sql"]

    res = {}
    # A: official fixed prompt, sent verbatim with an empty system prompt.
    out["sql"]["A"] = call("A", base, data.fixed_prompts()[qid], "")
    res["A"] = _exec(out["sql"]["A"], db)
    if "B" not in stages:
        out["exec"] = {k: _summ(v) for k, v in res.items()}
        return out
    out["sql"]["B"] = call("B", base, prompts.enriched(q), prompts.SYSTEM)
    res["B"] = _exec(out["sql"]["B"], db)

    for c in ("A", "B"):
        final = c
        if "repair" in stages:
            prob = _problem(res[c])
            if prob:
                fixed = call(f"{c}_repair", base, prompts.repair(q, out["sql"][c] or "(no query)", prob), prompts.SYSTEM)
                r2 = _exec(fixed, db)
                out["sql"][f"{c}_repair"] = fixed
                res[f"{c}_repair"] = r2
                final = f"{c}_repair"
        out["sql"][f"{c}_final"] = out["sql"][final]
        res[f"{c}_final"] = res[final]

    a, b = res["A_final"], res["B_final"]
    agree = a.ok and b.ok and a.key == b.key and bool(a.rows)
    out["agree"] = agree
    # vote without escalation: agreement, else the candidate without an execution problem, else B
    if agree or (_problem(b) is None) or (_problem(a) is not None):
        out["sql"]["vote"] = out["sql"]["B_final"]
    else:
        out["sql"]["vote"] = out["sql"]["A_final"]

    out["escalated_to"] = []
    if agree or "cascade" not in stages:
        out["sql"]["final"] = out["sql"]["vote"]
    else:
        cands = [(out["sql"]["A_final"] or "(none)", execute.preview(a)), (out["sql"]["B_final"] or "(none)", execute.preview(b))]
        cand_res = [a, b]
        final_sql = out["sql"]["vote"]
        for level, model_key in enumerate(LADDER[base]):
            out["escalated_to"].append(model_key)
            sql = call(f"arbiter_{model_key}", model_key, prompts.arbiter(q, cands), prompts.SYSTEM)
            r = _exec(sql, db)
            res[f"arbiter_{model_key}"] = r
            out["sql"][f"arbiter_{model_key}"] = sql
            if sql and _problem(r) is None:
                final_sql = sql
            last = level == len(LADDER[base]) - 1
            matches = r.ok and any(c.ok and c.key == r.key for c in cand_res)
            if matches or last:
                break
            cands.append((sql or "(none)", execute.preview(r)))
            cand_res.append(r)
        out["sql"]["final"] = final_sql
    out["exec"] = {k: _summ(v) for k, v in res.items()}
    return out


def load_ok() -> bool:
    """Optional machine-load gate: BIRDSQL_LOAD_FILE points to a JSON with {"high": bool}; True pauses the runner."""
    f = os.environ.get("BIRDSQL_LOAD_FILE")
    if not f or not os.path.exists(f):
        return True
    try:
        return not json.loads(open(f, encoding="utf-8-sig").read()).get("high", False)
    except (OSError, ValueError):
        return True
