"""Score every stage of a run (strict EX, same rule as the official script), build the ablation table, count
calls and time, and cross-check the aggregates with the unmodified official evaluation_ex.py.

  python scripts/report.py --run haiku --ids pilot
  python scripts/report.py --run haiku --ids all
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import data, paths, score  # noqa: E402
from score_official import score as official  # noqa: E402

STAGES = [
    ("A", "Fixed official prompt (baseline reproduction)"),
    ("B", "+ schema linking (enriched prompt, 1 call)"),
    ("B_final", "+ execution check and one repair round"),
    ("vote", "+ second candidate and vote by result (no escalation)"),
    ("final", "+ cascade: disagreements go to a larger model"),
]


def load(run: str, ids: list[int]) -> dict[int, dict]:
    recs = {}
    for line in (paths.RUNS / run / "questions.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        recs[r["qid"]] = r  # last record wins
    missing = [i for i in ids if i not in recs]
    if missing:
        raise SystemExit(f"{len(missing)} questions not run yet, e.g. {missing[:5]}")
    return {i: recs[i] for i in ids}


def completed(run: str) -> set[int]:
    done = set()
    for line in (paths.RUNS / run / "questions.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if "final" in r["sql"] and not any(c.get("error") for c in r["calls"]):
            done.add(r["qid"])
    return done


def bootstrap(correct: dict, ids: list[int], reps: int = 10_000, seed: int = 0) -> dict:
    """Percentile bootstrap over questions: CI of each stage's EX and of the paired gain final - A."""
    import random
    rng = random.Random(seed)
    n = len(ids)
    stages = [s for s in ("A", "B", "B_final", "vote", "final") if s in correct]
    draws = {s: [] for s in stages}
    gain = []
    for _ in range(reps):
        sample = [ids[rng.randrange(n)] for _ in range(n)]
        for s in stages:
            draws[s].append(100 * sum(correct[s][i] for i in sample) / n)
        if "final" in correct:
            gain.append(100 * sum(correct["final"][i] - correct["A"][i] for i in sample) / n)
    ci = lambda v: [round(sorted(v)[int(0.025 * reps)], 1), round(sorted(v)[int(0.975 * reps) - 1], 1)]  # noqa: E731
    out = {s: ci(v) for s, v in draws.items()}
    if gain:
        out["gain_final_minus_A"] = ci(gain)
    return out


def ledger_stats(run: str, ids: list[int]) -> dict:
    """Per-call model latency from the ledger (successful calls of these question ids only).

    Calls longer than 20 minutes are excluded: they span laptop standby, not model time."""
    import statistics
    want = set(ids)
    lat: dict[str, list[float]] = {}
    attempts = Counter()
    for line in (paths.RUNS / run / "ledger.jsonl").read_text(encoding="utf-8").splitlines():
        e = json.loads(line)
        parts = e["tag"].split(":")
        if len(parts) < 3 or int(parts[1]) not in want:
            continue
        attempts["ok" if e["ok"] else "failed"] += 1
        if e["ok"] and e["seconds"] < 1200 and "slot_wait_seconds" in e:
            lat.setdefault(e["model"], []).append(e["seconds"])
    return {"attempts_logged": dict(attempts), **_ledger_totals(run, want),
            "per_model": {m: {"calls": len(v), "median_s": round(statistics.median(v), 1), "mean_s": round(statistics.mean(v), 1)}
                          for m, v in lat.items()},
            "note": "latency = claude -p process time, measured on calls logged after slot waiting was separated "
                    "(earlier ledger entries mixed in the wait for a free slot and are left out)"}


def _ledger_totals(run: str, want: set[int]) -> dict:
    """Every `claude -p` process started for these questions (retries included), and an estimate of active
    wall time: the sum of gaps between consecutive calls, each gap capped at 5 minutes, so laptop standby and
    load-gate pauses are not counted. Runs that share the 2-process cap overlap in wall time."""
    from datetime import datetime
    ts, procs, secs = [], Counter(), 0.0
    for line in (paths.RUNS / run / "ledger.jsonl").read_text(encoding="utf-8").splitlines():
        e = json.loads(line)
        parts = e["tag"].split(":")
        if len(parts) < 3 or int(parts[1]) not in want:
            continue
        procs[e["model"]] += 1
        secs += min(e["seconds"], 1200)
        ts.append(datetime.fromisoformat(e["t"]))
    ts.sort()
    active = sum(min((b - a).total_seconds(), 300) for a, b in zip(ts, ts[1:]))
    return {"claude_processes": sum(procs.values()), "claude_processes_by_model": dict(procs),
            "claude_process_seconds": round(secs), "active_wall_seconds_estimate": round(active),
            "first_call": ts[0].isoformat() if ts else None, "last_call": ts[-1].isoformat() if ts else None}


def list_cost(run: str, recs: dict[int, dict]) -> dict:
    """List-price USD that Claude Code reports per call (`total_cost_usd`; runs here were paid by a
    subscription, so this is an equivalent, not a bill). For each question we take the last successful ledger
    entry of every stage that appears in its final record, so calls repeated by interrupted runs are not counted."""
    last: dict[tuple[int, str], float] = {}
    for line in (paths.RUNS / run / "ledger.jsonl").read_text(encoding="utf-8").splitlines():
        e = json.loads(line)
        parts = e["tag"].split(":")
        if len(parts) == 3 and e["ok"] and e.get("list_cost_usd") is not None:
            last[(int(parts[1]), parts[2])] = e["list_cost_usd"]
    need = {"A": ["A"], "B": ["B"], "B_final": ["B", "B_repair"], "vote": ["A", "A_repair", "B", "B_repair"], "final": None}
    n = len(recs)
    out = {}
    for stage, stages in need.items():
        tot = 0.0
        for i, r in recs.items():
            for c in r["calls"]:
                if stages is None or c["stage"] in stages:
                    tot += last.get((i, c["stage"]), 0.0)
        out[stage] = {"usd_total": round(tot, 2), "usd_per_question": round(tot / n, 4)}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--ids", default="pilot")
    ap.add_argument("--no-official", action="store_true")
    ap.add_argument("--common-with", nargs="*", default=[], help="with --ids common: other runs to intersect with")
    a = ap.parse_args()
    if a.ids == "pilot":
        ids = data.pilot_ids()
    elif a.ids == "all":
        ids = list(range(500))
    else:  # "common": every question finished by all the runs named in --common-with (interim report)
        ids = sorted(set.intersection(*[completed(r) for r in [a.run] + a.common_with]))
    recs = load(a.run, ids)
    qs = data.questions()
    present = [s for s, _ in STAGES if all(s in recs[i]["sql"] for i in ids)]
    table, correct = [], {}
    for stage, label in STAGES:
        if stage not in present:
            continue
        correct[stage] = {i: score.is_correct(i, recs[i]["sql"][stage]) for i in ids}
        row = {"stage": stage, "label": label, **score.summarize(correct[stage])}
        table.append(row)
    if all("A_final" in recs[i]["sql"] for i in ids):
        correct["A_final"] = {i: score.is_correct(i, recs[i]["sql"]["A_final"]) for i in ids}

    # calls and escalation
    calls_by_model, calls_by_stage = Counter(), Counter()
    llm_seconds = 0.0
    for i in ids:
        for c in recs[i]["calls"]:
            calls_by_model[c["model"]] += 1
            calls_by_stage[c["stage"]] += 1
            llm_seconds += c["seconds"]
    n = len(ids)
    pipe_calls = sum(len(recs[i]["calls"]) for i in ids)
    summary = {"run": a.run, "ids": a.ids, "n": n, "ablation": table,
               "calls": {"total": pipe_calls, "per_question": round(pipe_calls / n, 2), "by_model": dict(calls_by_model),
                         "by_stage": dict(calls_by_stage),
                         # includes waiting for a free slot (2 processes shared by two runs); see latency for model time
                         "call_seconds_incl_slot_wait_sum": round(llm_seconds),
                         "call_seconds_incl_slot_wait_per_question": round(llm_seconds / n, 1)}}
    if "final" in correct:
        agree = [i for i in ids if recs[i].get("agree")]
        dis = [i for i in ids if not recs[i].get("agree")]
        esc = Counter(m for i in ids for m in recs[i].get("escalated_to", []))
        summary["vote"] = {
            "agree_share": round(100 * len(agree) / n, 1),
            "ex_when_agree": round(100 * sum(correct["final"][i] for i in agree) / max(1, len(agree)), 1),
            "ex_when_disagree_final": round(100 * sum(correct["final"][i] for i in dis) / max(1, len(dis)), 1),
            "ex_when_disagree_B_final": round(100 * sum(correct["B_final"][i] for i in dis) / max(1, len(dis)), 1),
            "escalated_share": {m: round(100 * c / n, 1) for m, c in esc.items()},
        }
        if "A_final" in correct:
            summary["vote"]["oracle_A_or_B"] = round(100 * sum(correct["A_final"][i] or correct["B_final"][i] for i in ids) / n, 1)
    # per-database EX of the final stage
    last = table[-1]["stage"]
    by_db = {}
    for i in ids:
        by_db.setdefault(qs[i]["db_id"], []).append(correct[last][i])
    summary["by_database_" + last] = {d: {"n": len(v), "ex": round(100 * sum(v) / len(v), 1)} for d, v in sorted(by_db.items())}
    summary["bootstrap_95ci"] = bootstrap(correct, ids)
    summary["latency"] = ledger_stats(a.run, ids)
    summary["list_cost"] = list_cost(a.run, recs)
    pilot = set(data.pilot_ids())
    held = [i for i in ids if i not in pilot]
    if held and len(held) < len(ids):  # the pipeline was frozen on the pilot: report the other questions alone too
        summary["ex_without_pilot_questions"] = {"n": len(held), **{s: round(100 * sum(correct[s][i] for i in held) / len(held), 2)
                                                                     for s in correct}}
    summary["failed_calls_in_final_records"] = sum(1 for i in ids for c in recs[i]["calls"] if c.get("error"))
    sess = paths.RUNS / a.run / "sessions.jsonl"
    if sess.exists():
        summary["sessions"] = [json.loads(l) for l in sess.read_text(encoding="utf-8").splitlines()]
    # official cross-check and prediction files
    if not a.no_official:
        for row in table:
            pred = {i: recs[i]["sql"][row["stage"]] for i in ids}
            off = official(pred, None if a.ids == "all" else ids, label=f"{a.run}_{a.ids}_{row['stage']}")
            row["official_ex"] = off["official_ex"]
            if row["stage"] in ("A", "final"):
                row["official_soft_f1"] = official(pred, None if a.ids == "all" else ids,
                                                   label=f"{a.run}_{a.ids}_{row['stage']}", metric="f1")["official_f1"]
    paths.RESULTS.mkdir(exist_ok=True)
    (paths.RESULTS / "predictions").mkdir(exist_ok=True)
    for row in table:
        pred = {i: recs[i]["sql"][row["stage"]] for i in ids}
        (paths.RESULTS / "predictions" / f"{a.run}_{a.ids}_{row['stage']}.json").write_text(json.dumps(pred, indent=1), encoding="utf-8")
    per_q = {i: {s: int(correct[s][i]) for s in correct} for i in ids}
    summary["per_question_correct"] = per_q
    out = paths.RESULTS / f"{a.run}_{a.ids}.json"
    out.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_question_correct"}, indent=1))


if __name__ == "__main__":
    main()
