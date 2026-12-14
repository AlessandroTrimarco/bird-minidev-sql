"""Run-to-run check: the official fixed prompt sent again with the SAME configuration (default effort).

  python scripts/repeat_check.py --generate   # 80 new claude -p calls (40 Sonnet, 40 Haiku), at most 2 at a time
  python scripts/repeat_check.py              # score the stored re-run against the saved run

Sample: Sonnet on the first 40 ids of the effort check (results/sonnet_effort_check.json), Haiku on 40 ids drawn
with random.Random(1313). The new SQL is stored in results/repeat_check_sql.json. Each new query is scored with
birdsql.score.is_correct (same rule and 30 s shared budget as the official execute_model, and it agrees with the
official per-question verdicts on all 5,000 question-stage pairs). The saved verdict is the official
per-question verdict of stage A. A new query that is wrong under the 30 s rule is also run with a 120 s limit, to
flag answers that are right but too slow. Output: results/repeat_check.json.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import data, execute, llm, paths, prompts, score  # noqa: E402

MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5"}
SQL_FILE = paths.RESULTS / "repeat_check_sql.json"
OUT = paths.RESULTS / "repeat_check.json"


def sample() -> list[tuple[str, int]]:
    eff = json.loads((paths.RESULTS / "sonnet_effort_check.json").read_text(encoding="utf-8"))["ids"]
    rng = random.Random(1313)
    return [("sonnet", q) for q in eff[:40]] + [("haiku", q) for q in sorted(rng.sample(range(500), 40))]


def generate() -> None:
    res = json.loads(SQL_FILE.read_text(encoding="utf-8")) if SQL_FILE.exists() else {}
    fp = data.fixed_prompts()

    def job(j):
        base, q = j
        k = f"{base}:{q}"
        if k in res:
            return k, res[k]
        t0 = time.monotonic()
        try:
            txt, err = llm.complete_text(fp[q], MODELS[base], system="", tag="repeat"), ""
        except llm.LLMError as e:
            txt, err = "", str(e)[:200]
        return k, {"sql": prompts.extract_sql(txt), "seconds": round(time.monotonic() - t0, 1), "error": err}

    with ThreadPoolExecutor(2) as ex:
        for k, v in ex.map(job, sample()):
            res[k] = v
            SQL_FILE.write_text(json.dumps(res, indent=1), encoding="utf-8")


def evaluate() -> None:
    new = json.loads(SQL_FILE.read_text(encoding="utf-8"))
    out = {"what": "official fixed prompt re-sent with the same configuration as the saved run (default effort)",
           "scoring": "new query: birdsql.score.is_correct; saved query: official per-question verdict of stage A",
           "runs": {}}
    for base in ("sonnet", "haiku"):
        saved_sql = json.loads((paths.RESULTS / "predictions" / f"{base}_all_A.json").read_text(encoding="utf-8"))
        off = json.loads((paths.RESULTS / f"{base}_all_official_per_question.json").read_text(encoding="utf-8"))
        saved_ok = off["per_question"]["A"]
        ids = [q for b, q in sample() if b == base]
        per_q, flips, same_text = {}, [], 0
        for q in ids:
            n = new[f"{base}:{q}"]
            ok_new = bool(score.is_correct(q, n["sql"]))
            ok_old = saved_ok[str(q)] == 1
            same_text += (n["sql"] or "").strip() == (saved_sql[str(q)] or "").strip()
            per_q[q] = {"saved_correct": ok_old, "rerun_correct": ok_new}
            if not ok_new and n["sql"]:  # was it only too slow? same set rule, 120 s instead of the shared 30 s
                db = data.questions()[q]["db_id"]
                r120 = execute.run(n["sql"], db, timeout=120, max_rows=10_000_000)
                if r120.ok and r120.key == score.gold_key(q):
                    per_q[q]["correct_only_with_120s_limit"] = round(r120.seconds, 1)
            if ok_new != ok_old:
                flips.append(q)
        out["runs"][base] = {
            "n": len(ids),
            "sample": "first 40 ids of the effort check" if base == "sonnet" else "random.Random(1313).sample(range(500), 40)",
            "saved_correct": sum(v["saved_correct"] for v in per_q.values()),
            "rerun_correct": sum(v["rerun_correct"] for v in per_q.values()),
            "verdicts_changed": len(flips), "verdicts_changed_ids": flips,
            "identical_sql_text": same_text,
            "rerun_correct_only_with_120s_limit": [q for q, v in per_q.items() if "correct_only_with_120s_limit" in v],
            "errors": sum(1 for q in ids if new[f"{base}:{q}"]["error"]),
            "per_question": per_q}
        r = out["runs"][base]
        print(base, "n", r["n"], "saved", r["saved_correct"], "rerun", r["rerun_correct"],
              "verdicts changed", r["verdicts_changed"], "identical SQL text", r["identical_sql_text"])
    pool(out)
    OUT.write_text(json.dumps(out, indent=1), encoding="utf-8", newline="\n")


def pool(out: dict) -> None:
    """Pooled flip share, the run-noise SD it implies (with a 95% range), and the direction of the flips."""
    from math import comb, sqrt

    for r in out["runs"].values():
        pq = r["per_question"].values()
        r["wrong_to_right"] = sum(1 for v in pq if v["rerun_correct"] and not v["saved_correct"])
        r["right_to_wrong"] = sum(1 for v in pq if v["saved_correct"] and not v["rerun_correct"])
        k, n = max(r["wrong_to_right"], r["right_to_wrong"]), r["wrong_to_right"] + r["right_to_wrong"]
        # two-sided exact sign test: are the flips lopsided toward one run?
        r["sign_test_p_two_sided"] = round(min(1.0, 2 * sum(comb(n, j) for j in range(k, n + 1)) / 2 ** n), 3) if n else None
    changed = sum(r["verdicts_changed"] for r in out["runs"].values())
    total = sum(r["n"] for r in out["runs"].values())
    share = changed / total
    # If question i is solved with probability pi_i in a run, two independent runs disagree on it with probability
    # 2*pi_i*(1-pi_i), and one run's verdict has variance pi_i*(1-pi_i). So a flip share p between two runs means a
    # per-question variance of p/2, and the SD of a 500-question EX from run noise alone is 100*sqrt(p/2/500).
    sd = lambda p: round(100 * (p / 2 / 500) ** 0.5, 2)  # noqa: E731
    z = 1.96  # Wilson 95% interval for the flip share
    c = (share + z * z / (2 * total)) / (1 + z * z / total)
    h = z * sqrt(share * (1 - share) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    out["pooled"] = {"n": total, "verdicts_changed": changed, "share": round(share, 3),
                     "share_ci95_wilson": [round(c - h, 3), round(c + h, 3)],
                     "run_noise_sd_points_500q": sd(share),
                     "run_noise_sd_points_500q_range": [sd(c - h), sd(c + h)],
                     "note": "run_noise_sd = 100*sqrt(p/2/500): SD of a 500-question EX from sampling noise alone, "
                             "if a share p of verdicts flips between two runs. The range uses the Wilson 95% interval "
                             "of p. The Sonnet half is the first 40 ids of the effort-check sample (ids 1 to 245, from 7 of "
                             "the 11 databases), not a random sample of the 500."}
    print("pooled", out["pooled"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--generate", action="store_true")
    ap.add_argument("--pooled", action="store_true", help="only recompute the pooled statistics of the stored results")
    a = ap.parse_args()
    if a.pooled:
        out = json.loads(OUT.read_text(encoding="utf-8"))
        pool(out)
        OUT.write_text(json.dumps(out, indent=1), encoding="utf-8", newline="\n")
        raise SystemExit
    if a.generate:
        generate()
    evaluate()
