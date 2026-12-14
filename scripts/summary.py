"""Combine the per-run reports into results/summary_all.json and the results table of README.md.

  python scripts/summary.py            # needs results/<run>_all.json and results/<run>_all_official_per_question.json
  python scripts/summary.py --ids pilot

Headline EX: per-question verdicts of the official execute_model() (scripts/official_per_question.py), so the
EX, the per-difficulty split and the bootstrap interval all come from the same verdicts. The aggregate printed
by the official evaluation_ex.py command line (4 worker processes) is shown next to it as a cross-check.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from birdsql import data, paths  # noqa: E402

CARD = "https://huggingface.co/datasets/birdsql/bird_mini_dev"
PUBLISHED = [  # fixed-prompt baseline table of the dataset card, SQLite column (read 2026-12-13)
    ("Claude Opus 5.5", 90.00), ("GPT-6.1 Sol", 88.00), ("Claude Sonnet 5.5", 86.60), ("Claude Haiku 5.5", 59.60),
    ("Empirical upper bound (any evaluated model correct)", 99.60),
]
NAMES = {"haiku": "Haiku 5.5", "sonnet": "Sonnet 5.5"}
ARBITER = {"haiku": "Sonnet, then Opus", "sonnet": "Opus"}
LABELS = {"A": "Official fixed prompt (our reproduction)", "B": "+ schema linking (enriched prompt, 1 call)",
          "B_final": "+ execution check and one repair round", "vote": "+ second candidate and vote by result"}


def stage_calls(rep: dict, stage: str) -> float:
    """Average model calls per question needed to produce this stage's answer."""
    by = rep["calls"]["by_stage"]
    n = rep["n"]
    need = {"A": ["A"], "B": ["B"], "B_final": ["B", "B_repair"],
            "vote": ["A", "A_repair", "B", "B_repair"]}.get(stage)
    if need is None:  # final: everything
        return rep["calls"]["per_question"]
    return round(sum(by.get(s, 0) for s in need) / n, 2)


def step_gains(correct: dict, ids: list[int], reps: int = 10_000, seed: int = 0) -> dict:
    """Paired percentile bootstrap of each stage minus the stage before it (EX points)."""
    import random

    order = [s for s in ("A", "B", "B_final", "vote", "final") if s in correct]
    rng = random.Random(seed)
    n = len(ids)
    draws = {f"{a}->{b}": [] for a, b in zip(order, order[1:])}
    for _ in range(reps):
        sample = [ids[rng.randrange(n)] for _ in range(n)]
        for a, b in zip(order, order[1:]):
            draws[f"{a}->{b}"].append(100 * sum(correct[b][i] - correct[a][i] for i in sample) / n)
    out = {}
    for a, b in zip(order, order[1:]):
        v = sorted(draws[f"{a}->{b}"])
        out[f"{a}->{b}"] = {"ex_points": round(100 * sum(correct[b][i] - correct[a][i] for i in ids) / n, 2),
                            "ci95": [round(v[int(0.025 * reps)], 1), round(v[int(0.975 * reps) - 1], 1)],
                            "questions_changed": sum(correct[b][i] != correct[a][i] for i in ids)}
    return out


def paired_gain(correct: dict, ids: list[int], a: str, b: str, reps: int = 10_000, seed: int = 0) -> dict:
    """Stage b minus stage a on a subset of questions, with a paired percentile bootstrap (EX points)."""
    import random

    rng = random.Random(seed)
    n = len(ids)
    v = sorted(100 * sum(correct[b][i] - correct[a][i] for i in (ids[rng.randrange(n)] for _ in range(n))) / n
               for _ in range(reps))
    return {"n": n, "ex_a": round(100 * sum(correct[a][i] for i in ids) / n, 2),
            "ex_b": round(100 * sum(correct[b][i] for i in ids) / n, 2),
            "ex_points": round(100 * sum(correct[b][i] - correct[a][i] for i in ids) / n, 2),
            "ci95": [round(v[int(0.025 * reps)], 1), round(v[int(0.975 * reps) - 1], 1)]}


def main() -> None:
    from report import bootstrap

    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default="all")
    a = ap.parse_args()
    qs = data.questions()
    pilot = set(data.pilot_ids())
    reps, offs = {}, {}
    for run in ("haiku", "sonnet"):
        f = paths.RESULTS / f"{run}_{a.ids}.json"
        g = paths.RESULTS / f"{run}_{a.ids}_official_per_question.json"
        if f.exists() and g.exists():
            reps[run] = json.loads(f.read_text(encoding="utf-8"))
            offs[run] = {s: {int(i): v for i, v in d.items()} for s, d in
                         json.loads(g.read_text(encoding="utf-8"))["per_question"].items()}
    if not reps:
        raise SystemExit("run scripts/report.py and scripts/official_per_question.py first")

    secs_f = paths.RESULTS / "seconds_per_question.json"  # scripts/seconds_per_question.py
    secs = json.loads(secs_f.read_text(encoding="utf-8"))["runs"] if secs_f.exists() else {}
    rows, md = [], []
    md.append("| Pipeline | Stage | EX | 95% CI | EX, official CLI (4 workers) | model calls / question | list price / question | escalated |")
    md.append("|---|---|---|---|---|---|---|---|")
    gains = {}
    for run, rep in reps.items():
        correct = offs[run]
        ids = sorted(correct["A"])
        ci = bootstrap(correct, ids)
        gains[run] = {"ex_points": round(100 * sum(correct["final"][i] - correct["A"][i] for i in ids) / len(ids), 2),
                      "ci95": ci.get("gain_final_minus_A"), "steps": step_gains(correct, ids)}
        # How much of the gain comes before the cascade (no larger model involved), and whether the gain holds
        # outside the 50 pilot questions the pipeline was designed on.
        g = gains[run]
        g["without_cascade_vote_minus_A"] = paired_gain(correct, ids, "A", "vote")
        g["cascade_share_of_gain"] = round(g["steps"]["vote->final"]["ex_points"] / g["ex_points"], 3) if g["ex_points"] else None
        g["final_minus_A_by_pilot_split"] = {
            "non_pilot": paired_gain(correct, [i for i in ids if i not in pilot], "A", "final"),
            "pilot": paired_gain(correct, [i for i in ids if i in pilot], "A", "final")}
        for st in rep["ablation"]:
            s = st["stage"]
            v = correct[s]
            ex = 100 * sum(v.values()) / len(v)
            chal = [i for i in ids if qs[i]["difficulty"] == "challenging"]
            held = [i for i in ids if i not in pilot]
            esc = ", ".join(f"{m} {x:.0f}%" for m, x in rep["vote"]["escalated_share"].items()) if s == "final" else ""
            cost = rep["list_cost"][s]["usd_per_question"]
            row = {"pipeline": NAMES[run], "stage": s, "label": LABELS.get(s, f"+ cascade: disagreements go to {ARBITER[run]}"),
                   "n": len(v), "ex": round(ex, 2), "ci95": ci[s],
                   "challenging_ex": round(100 * sum(v[i] for i in chal) / len(chal), 2),
                   "ex_without_pilot_questions": round(100 * sum(v[i] for i in held) / len(held), 2) if held else None,
                   "official_cli_ex_4_workers": st.get("official_ex"), "our_scorer_ex": st["ex"],
                   "calls_per_question": stage_calls(rep, s), "list_usd_per_question": cost,
                   "escalated": rep["vote"]["escalated_share"] if s == "final" else None,
                   "official_cli_soft_f1": st.get("official_soft_f1"),
                   "model_seconds_per_question": secs.get(run, {}).get("mean_seconds", {}).get(s)}
            rows.append(row)
            cli = f"{row['official_cli_ex_4_workers']:.1f}" if row["official_cli_ex_4_workers"] is not None else "n/a"
            md.append(f"| {NAMES[run]} | {row['label']} | **{ex:.1f}** | {ci[s][0]:.1f}–{ci[s][1]:.1f} | {cli} | "
                      f"{row['calls_per_question']:.2f} | ${cost:.3f} | {esc} |")
    md.append("")
    md.append("Fixed prompt against the full pipeline, with the official Soft-F1 and the model time per question:")
    md.append("")
    md.append("| System | EX | Soft-F1, official CLI | model seconds / question | list price / question |")
    md.append("|---|---|---|---|---|")
    for r in rows:
        if r["stage"] in ("A", "final"):
            name = f"{r['pipeline']}, {'fixed prompt' if r['stage'] == 'A' else 'full pipeline'}"
            f1 = f"{r['official_cli_soft_f1']:.2f}" if r["official_cli_soft_f1"] is not None else "n/a"
            sec = f"{r['model_seconds_per_question']:.1f}" if r["model_seconds_per_question"] is not None else "n/a"
            md.append(f"| {name} | {r['ex']:.1f} | {f1} | {sec} | ${r['list_usd_per_question']:.3f} |")
    md.append("")
    md.append(f"Published fixed-prompt baselines, SQLite, same 500 questions ([dataset card]({CARD})):")
    md.append("")
    md.append("| System | EX |")
    md.append("|---|---|")
    for name, ex in PUBLISHED:
        md.append(f"| {name} | {ex:.1f} |")
    table = "\n".join(md)

    summary = {"ids": a.ids, "metric": "strict EX (%), official execute_model per question, sequential",
               "rows": rows,
               "published_baselines": [{"system": n, "ex": e, "source": CARD} for n, e in PUBLISHED],
               "runs": {r: {"n": rep["n"], "calls": rep["calls"], "vote": rep.get("vote"), "list_cost": rep.get("list_cost"),
                            "latency": rep.get("latency"), "sessions": rep.get("sessions"),
                            "gain_final_minus_fixed_prompt": gains[r],
                            "seconds_per_question": secs.get(r)}
                        for r, rep in reps.items()}}
    (paths.RESULTS / f"summary_{a.ids}.json").write_text(json.dumps(summary, indent=1), encoding="utf-8", newline="\n")
    if a.ids == "all":
        readme = paths.ROOT / "README.md"
        text = readme.read_text(encoding="utf-8")
        text = re.sub(r"<!-- RESULTS -->.*?<!-- /RESULTS -->", lambda _: f"<!-- RESULTS -->\n{table}\n<!-- /RESULTS -->",
                      text, flags=re.S)
        readme.write_text(text, encoding="utf-8", newline="\n")
    print(table)


if __name__ == "__main__":
    main()
