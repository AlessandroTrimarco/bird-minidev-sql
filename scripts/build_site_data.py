"""Copy the numbers the results page shows into site/data/results.json, straight from results/.

  python scripts/build_site_data.py

The page (site/index.html + site/app.js) types no number itself: every figure is read from this file.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import paths  # noqa: E402

OUT = paths.ROOT / "site" / "data" / "results.json"


def load(name: str):
    f = paths.RESULTS / name
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def main() -> None:
    summ = load("summary_all.json")
    gold, scorer, effort = load("gold_check.json"), load("scorer_check.json"), load("sonnet_effort_check.json")
    rep, replay = load("repeat_check.json"), load("replay_check.json")
    rows = {f"{r['pipeline'].split()[0].lower()}_{r['stage']}": r for r in summ["rows"]}
    preds = paths.RESULTS / "predictions"
    same = (preds / "sonnet_all_vote.json").read_bytes() == (preds / "sonnet_all_B_final.json").read_bytes()
    runs = summ["runs"]
    pq = {b: load(f"{b}_all_official_per_question.json")["per_question"] for b in ("haiku", "sonnet")}
    h_final, s_fixed = pq["haiku"]["final"], pq["sonnet"]["A"]
    versus = {"only_haiku_pipeline": sum(1 for q in h_final if h_final[q] and not s_fixed[q]),
              "only_sonnet_fixed_prompt": sum(1 for q in h_final if s_fixed[q] and not h_final[q])}
    data = {
        "sources": ["results/summary_all.json", "results/seconds_per_question.json", "results/repeat_check.json", "results/replay_check.json",
                    "results/timeouts_during_run.json",
                    "results/gold_check.json", "results/scorer_check.json", "results/sonnet_effort_check.json",
                    "results/predictions/"],
        "rows": summ["rows"],
        "row": rows,
        "published": summ["published_baselines"],
        "gain": {b: runs[b]["gain_final_minus_fixed_prompt"] for b in runs},
        "vote": {b: runs[b]["vote"] for b in runs},
        "calls": {b: runs[b]["calls"] for b in runs},
        "latency": {b: runs[b]["latency"]["per_model"] for b in runs},
        "seconds_coverage": {b: (runs[b].get("seconds_per_question") or {}).get("questions_with_clean_timing") for b in runs},
        "sonnet_vote_identical_to_B_final": same,
        "haiku_pipeline_vs_sonnet_fixed_prompt": versus,
        "pilot_max_gap": round(max(abs(r["ex"] - r["ex_without_pilot_questions"]) for r in summ["rows"]), 2),
        "gold": {"errors": gold["errors"], "empty": gold["empty_results"], "queries": gold["queries"]},
        "scorer": {"gold_sequential": scorer["gold_as_prediction"]["official_execute_model_sequential_ex"],
                   "gold_cli_4_workers": scorer["gold_as_prediction"]["official_cli_4_workers_ex"],
                   "select1": scorer["deliberately_wrong_predictions"]["official_cli_4_workers_ex"]},
        "effort_check": {k: effort[k] for k in ("n", "default_effort_ex", "high_effort_ex", "only_high", "only_default")},
        "study": load("seconds_per_question.json")["study"],
    }
    if rep:
        data["repeat"] = {b: {k: v for k, v in r.items() if k != "per_question"} for b, r in rep["runs"].items()}
        data["repeat_pooled"] = rep["pooled"]
    if replay:
        full = [v for r in replay["runs"].values() for v in r["ex_change_points_by_stage"].values()]
        resc = [v for r in (replay.get("rescore") or {}).values() for v in r["ex_change_points_by_stage"].values()]
        data["replay"] = {"total": replay["total_with_a_different_path"], "of": replay["total_questions"],
                          "by_run": {b: r["n_questions_with_a_different_path"] for b, r in replay["runs"].items()},
                          # the change with the largest size, sign kept (negative = the replay scored lower)
                          "full_replay_max_ex_change": max(full, key=abs),
                          "rescored_max_ex_change": max(resc, key=abs) if resc else None}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1), encoding="utf-8", newline="\n")
    print("wrote", OUT.relative_to(paths.ROOT))


if __name__ == "__main__":
    main()
