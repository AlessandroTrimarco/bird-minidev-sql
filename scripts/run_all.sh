#!/usr/bin/env bash
# Full reproduction. Every model call is cached under runs/, so re-running resumes where it stopped.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PY:-python}
$PY scripts/setup_data.py
$PY scripts/check_gold.py                       # 500 reference queries must execute with 0 errors
$PY scripts/profile_dbs.py                      # one-time column profiles (about 5 min)
$PY scripts/run.py --base haiku  --ids all      # baseline + full Haiku pipeline (Sonnet/Opus on disagreements)
$PY scripts/run.py --base sonnet --ids all      # baseline + full Sonnet pipeline (Opus on disagreements)
$PY scripts/report.py --run haiku  --ids all       # ablation, calls, list price, official CLI cross-check
$PY scripts/report.py --run sonnet --ids all
$PY scripts/official_per_question.py --run haiku  # per-question verdicts of the official execute_model()
$PY scripts/official_per_question.py --run sonnet
$PY scripts/seconds_per_question.py               # model seconds per question from the call ledgers
$PY scripts/summary.py                            # results/summary_all.json + README table
$PY scripts/build_site_data.py                    # site/data/results.json for the results page
