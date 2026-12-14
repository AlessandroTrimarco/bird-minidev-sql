# bird-minidev-sql

**Results page: https://alessandrotrimarco.github.io/bird-minidev-sql/**

**Main result:** on BIRD Mini-Dev (2026 update, SQLite, official scorer), Claude Haiku 5.5 goes from **61.6** execution accuracy (our reproduction of the official fixed prompt) to **72.0** with verification alone (schema linking, an execution check, one repair round and a second candidate), and to **80.0** when the 30% of questions where its two candidates disagree are sent to Sonnet 5.5, and in a few cases Opus 5.5, which write the final query: +18.4 points in all (95% CI +14.8 to +22.0), of which the cascade gives 8.0. Around Sonnet 5.5 the same pipeline goes from 83.4 to **90.4** (official CLI: 89.8), but 5.6 of those 7.0 points come from Opus 5.5 rewriting the 15% of questions where Sonnet's candidates disagree. The published Opus 5.5 fixed-prompt score is 90.0, from a different harness (see [What the numbers say](#what-the-numbers-say)).

Text-to-SQL on **BIRD Mini-Dev, 2026 update, SQLite dialect**: 500 questions over 11 real databases, scored with the **official BIRD evaluation code**. The question is how much of the gap between a small and a large model you can close by checking the small model's queries, and how much still needs the larger model. The pipeline links the schema without an LLM, runs each query, repairs it once, writes a second candidate and compares results, and sends only the disagreements to a larger model, so the final numbers include those larger-model calls. The table reports every stage, so the gain before and after the cascade can be read separately.

![Results page](docs/screenshot.png)

<!-- RESULTS -->
| Pipeline | Stage | EX | 95% CI | EX, official CLI (4 workers) | model calls / question | list price / question | escalated |
|---|---|---|---|---|---|---|---|
| Haiku 5.5 | Official fixed prompt (our reproduction) | **61.6** | 57.4–65.8 | 61.6 | 1.00 | $0.002 |  |
| Haiku 5.5 | + schema linking (enriched prompt, 1 call) | **69.2** | 65.2–73.2 | 69.2 | 1.00 | $0.003 |  |
| Haiku 5.5 | + execution check and one repair round | **71.6** | 67.6–75.6 | 71.6 | 1.04 | $0.004 |  |
| Haiku 5.5 | + second candidate and vote by result | **72.0** | 68.0–76.0 | 72.0 | 2.09 | $0.006 |  |
| Haiku 5.5 | + cascade: disagreements go to Sonnet, then Opus | **80.0** | 76.4–83.4 | 80.0 | 2.40 | $0.022 | sonnet 30%, opus 1% |
| Sonnet 5.5 | Official fixed prompt (our reproduction) | **83.4** | 80.0–86.6 | 81.8 | 1.00 | $0.025 |  |
| Sonnet 5.5 | + schema linking (enriched prompt, 1 call) | **82.8** | 79.4–86.0 | 81.4 | 1.00 | $0.043 |  |
| Sonnet 5.5 | + execution check and one repair round | **84.8** | 81.6–88.0 | 84.0 | 1.02 | $0.044 |  |
| Sonnet 5.5 | + second candidate and vote by result | **84.8** | 81.6–88.0 | 84.2 | 2.05 | $0.071 |  |
| Sonnet 5.5 | + cascade: disagreements go to Opus | **90.4** | 87.8–92.8 | 89.8 | 2.20 | $0.085 | opus 15% |

Fixed prompt against the full pipeline, with the official Soft-F1 and the model time per question:

| System | EX | Soft-F1, official CLI | model seconds / question | list price / question |
|---|---|---|---|---|
| Haiku 5.5, fixed prompt | 61.6 | 66.12 | 7.6 | $0.002 |
| Haiku 5.5, full pipeline | 80.0 | 82.37 | 17.8 | $0.022 |
| Sonnet 5.5, fixed prompt | 83.4 | 82.49 | 6.9 | $0.025 |
| Sonnet 5.5, full pipeline | 90.4 | 88.85 | 14.9 | $0.085 |

Published fixed-prompt baselines, SQLite, same 500 questions ([dataset card](https://huggingface.co/datasets/birdsql/bird_mini_dev)):

| System | EX |
|---|---|
| Claude Opus 5.5 | 90.0 |
| GPT-6.1 Sol | 88.0 |
| Claude Sonnet 5.5 | 86.6 |
| Claude Haiku 5.5 | 59.6 |
| Empirical upper bound (any evaluated model correct) | 99.6 |
<!-- /RESULTS -->

- **EX** is strict execution accuracy over all 500 questions: the predicted query returns the same *set* of rows as the reference query. Each question's verdict comes from the official `execute_model()` of `evaluation_ex.py`, imported unmodified and run one query at a time (see [Scoring](#scoring)). The 95% interval is a percentile bootstrap over questions.
- **Soft-F1** is the official `evaluation_f1.py` metric, from its command line with 4 workers. It was computed for the fixed prompt and the full pipeline only.
- **Model calls / question** counts every `claude -p` call the stage needs, including repairs and arbiters. **Model seconds / question** is the `claude -p` process time of those calls, summed per question (the pipeline is sequential) and averaged over the 433 Haiku and 423 Sonnet questions whose calls all have a clean timing in the ledger; SQL execution time is not included (`results/seconds_per_question.json`). **List price** is the per-call `total_cost_usd` that Claude Code reports. The runs were paid by a Claude subscription, so this is a price equivalent, not a bill.
- **Escalated** is the share of questions where the two candidates disagreed and a larger model was called.

## What the numbers say

Step gains below are paired bootstrap intervals over questions (`gain_final_minus_fixed_prompt.steps` in `results/summary_all.json`). They do not include run-to-run noise, which is about 1.3 points per run, with a 95% range of 1.04 to 1.65 (see the reproduction bullet below).

- **Haiku: +18.4 points (95% CI +14.8 to +22.0), and 43% of it needs a bigger model.** Without the cascade, verification alone takes Haiku from 61.6 to 72.0 (+10.4, CI +5.8 to +15.0). Schema linking adds 7.6 points (CI +3.0 to +12.2). The repair round adds 2.4: it only touches answers that failed or returned no rows, and all 12 questions it changed went from wrong to right (CI +1.2 to +3.8). The vote alone makes no measurable change (+0.4, 2 questions). The cascade adds 8.0 (CI +5.4 to +10.8): Sonnet writes the final query on the 30% of questions where Haiku's candidates disagree, and Opus decides 1% of the questions. At about $0.022 per question in list price, the Haiku pipeline costs about the same as one Sonnet fixed-prompt call ($0.025) and stays 3.4 points below it (49 questions only the pipeline solves, 66 only Sonnet solves). It does not get close to Opus (90.0 published).
- **Sonnet: the pipeline reaches 90.4 (+7.0, CI +4.4 to +9.6), and 80% of that gain comes from Opus.** The pipeline calls Opus on the 15% of questions where Sonnet's candidates disagree, and that step adds 5.6 points (CI +3.2 to +8.0); without it the Sonnet pipeline scores 84.8 (+1.4, CI −2.2 to +5.0). The final 90.4 is level with the published Opus 5.5 fixed-prompt score of 90.0 (the official CLI scores the same predictions 89.8; both are inside the 87.8 to 92.8 interval), but that comparison mixes harnesses: 90.0 is the BIRD team's run, in our harness Sonnet's fixed prompt scores 3.2 points below its own published number (83.4 against 86.6), and we did not run Opus on the fixed prompt. Within the pipeline, schema linking makes no measurable change for Sonnet (−0.6, CI −4.2 to +3.2) and the repair adds 2.0 (10 questions, all wrong to right).
- **For Sonnet the vote changes no answer.** `results/predictions/sonnet_all_vote.json` and `sonnet_all_B_final.json` are identical, so in the Sonnet pipeline the second candidate only decides which questions are escalated to Opus. The official command line with 4 workers still scores that identical file 84.0 and 84.2: its aggregate depends on machine load, which is why the headline uses per-question verdicts.
- **Agreement is a weak correctness signal for a small model.** Haiku's two candidates agree on 70% of the questions, but only 78.9% of those agreed answers are right: both candidates make the same mistake, and no vote can see it. For Sonnet, the candidates agree on 85% and 91.5% of those are right. The ceiling of "A or B is right" is 81.6% for Haiku and 92.6% for Sonnet.
- **The gains hold on the 450 questions outside the pilot.** The pipeline was designed on a 50-question pilot that is part of the 500. On the other 450 questions alone, the full pipeline gains +18.9 points for Haiku (CI +14.9 to +22.9) and +6.4 for Sonnet (CI +3.8 to +9.1), against +18.4 and +7.0 on all 500. On the 50 pilot questions the gains are +14.0 (CI +6.0 to +24.0) and +12.0 (CI +4.0 to +22.0), too few questions to read much into (`final_minus_A_by_pilot_split` in `results/summary_all.json`).
- **The reproduction is close for Haiku and 3.2 points low for Sonnet, and one run carries about 1.3 points of noise.** With the official prompt, Haiku 5.5 scores 61.6 against the published 59.6, and Sonnet 5.5 scores 83.4 against 86.6. To measure run-to-run variation, the fixed prompt was sent again with the same configuration as the saved run (`scripts/repeat_check.py`, `results/repeat_check.json`). On 40 Sonnet questions the saved run had 30 verdicts correct and the new run 34, and 8 of the 40 verdicts changed (one new answer, question 204, is right but took 84 s to run; with a 120 s limit it would make 35 of 40 and 7 changed). On 40 random Haiku questions (seed 1313) both runs had 22 correct, with 6 of the 40 verdicts different. With 14 of 80 verdicts (17.5%) changing between two identical runs, one 500-question run has a standard deviation of about 1.3 points from model sampling alone (1.04 to 1.65 over the 95% interval of the flip share). Two caveats: the Sonnet half is not a random sample (it is the first 40 ids of the effort-check sample, ids 1 to 245 from 7 of the 11 databases), and its flips lean one way, 6 wrong to right against 2 right to wrong (sign test p = 0.29, not significant). If the saved Sonnet fixed-prompt run is on the low side, the +7.0 Sonnet gain is somewhat overstated. That covers part of Sonnet's 3.2-point gap, not necessarily all of it; the dataset card does not give effort or thinking settings, so the rest cannot be told apart from configuration differences. Every gain above is measured against our own reproduction, not against the published number.
- **Cost of the whole study:** 2,657 `claude -p` calls: 2,577 in the call ledgers (both pipelines, the pilot, interrupted and redone questions, and the effort check) and 80 for the same-configuration rerun. The ledgered calls took about 4.8 hours of active wall time with at most 2 calls in flight (`results/seconds_per_question.json`). Median latency per call: Haiku 6.9 s, Sonnet 6.1–7.3 s, Opus 10.3–11.0 s. Model time per question: 7.6 s for Haiku's fixed prompt and 17.8 s for its full pipeline, 6.9 s and 14.9 s for Sonnet.

## The benchmark

- **Questions:** [`birdsql/bird_mini_dev`](https://huggingface.co/datasets/birdsql/bird_mini_dev) on Hugging Face, file `data/mini_dev_sqlite.jsonl` (SHA-256 `926af2a0…b54a2606`, 500 rows, ids 0–499). The 2026 update reviewed questions, evidence and gold SQL, and removed evidence that gave away schema links, query plans or answers. 460 of the 500 questions are labelled *challenging*, 32 *moderate* and 8 *simple*.
- **Databases:** the SQLite files of the official `minidev.zip` (MD5 `7beb6dab11e65f0fde563e644a1ea319`). The zip predates the 2026 annotations, so before scoring anything all 500 gold queries were run against it: **0 errors, 0 empty results** (`results/gold_check.json`).
- **Fixed-prompt baseline:** the official prompts in `baseline_inference/mini_dev_sqlite.jsonl`, sent byte for byte with an empty system prompt. They pass the official `validate_baseline_inference.py` hash checks.
- **Published numbers** come from the baseline table of the [dataset card](https://huggingface.co/datasets/birdsql/bird_mini_dev) (read on 2026-12-13). The card does not say which effort or thinking settings were used for each model.

## How a question flows

```mermaid
flowchart LR
  Q[question + evidence] --> A[Candidate A<br/>official fixed prompt]
  Q --> L[schema linking, no LLM<br/>profiles + BM25 + value match]
  L --> B[Candidate B<br/>enriched prompt]
  A --> XA[execute<br/>read-only, 30 s]
  B --> XB[execute]
  XA -->|error / 0 rows / only NULLs| RA[1 repair round]
  XB -->|error / 0 rows / only NULLs| RB[1 repair round]
  XA --> V{same result set?}
  XB --> V
  RA --> V
  RB --> V
  V -->|yes| F[answer]
  V -->|no| S[arbiter one size up<br/>sees both queries + results]
  S -->|matches a candidate| F
  S -->|matches neither| O[Opus decides among three]
  O --> F
```

1. **Candidate A** is the official fixed prompt, so the baseline and the first candidate are the same call.
2. **Schema linking without an LLM** (`birdsql/schema.py`). Every column is profiled once: row count, NULL share, distinct count, most frequent values, range. The official `database_description/*.csv` notes are attached. For each question, BM25 ranks columns by table, column, description and value notes, and phrases of the question are matched against stored values, ignoring case. That is how the model learns that the watermark is stored as `'abzan'`, not `'Abzan'`.
3. **Candidate B** is written by the same model from the enriched schema and these hints.
4. **Execution check.** Both candidates run read-only with a 30 s limit. A candidate that errors, returns no rows or returns only NULLs gets one repair call with the error message.
5. **Vote by result.** If A and B return the same set of rows (what EX compares), that answer is accepted with no further calls. Without a cascade, a disagreement keeps B unless B has an execution problem and A does not.
6. **Cascade.** Disagreements go to the next model up, which sees both queries and the first rows of each result and writes the final query. For the Haiku pipeline that is Sonnet, and Opus decides only when Sonnet's result matches neither candidate. For the Sonnet pipeline it is Opus.

The pipeline was designed on a 50-question pilot (a fixed sample stratified by database, `birdsql/data.py`) and frozen before the full run. The pilot questions are part of the 500, so `results/summary_all.json` also reports every stage on the other 450 questions alone.

## Scoring

The official `evaluation_ex.py` runs the predicted and the gold query inside one 30-second `func_timeout`, in a pool of worker processes, and prints only aggregates. On a laptop this makes the aggregate move between identical runs: some queries run close to the 30 s budget (11 of Sonnet's fixed-prompt queries hit the limit during the run, `results/timeouts_during_run.json`), and whether they finish depends on what else the CPU is doing. A timed-out query also keeps running in its thread, because `func_timeout` cannot interrupt SQLite, so it slows down the next queries in the same worker. Even the gold queries scored against themselves gave 99.8%, not 100%, with 4 workers.

So the headline numbers use `scripts/official_per_question.py`. It imports the official `execute_model()` unmodified and calls it for every distinct (question, SQL) pair, one at a time, in a fresh worker process after every failure. Same timeout, same set comparison, same 0 for errors, with per-question verdicts that can be bootstrapped and split by difficulty. The aggregate of the official command line with 4 workers is in the table as a cross-check. Our own scorer (`birdsql/score.py`, same rule) agrees with these verdicts on all 5,000 (question, stage) pairs; gold queries scored against themselves give 100% this way, and `SELECT 1` for every question gives 1.2% with the official command line (6 gold answers are the single value 1; `results/scorer_check.json`).

## Limits

- **This is not the fixed-prompt protocol.** The pipeline makes 2–3 model calls per question, executes queries against the database, and uses larger models on disagreements. Its numbers are not leaderboard entries next to the fixed-prompt table; they answer "how far does a small model get with verification around it".
- **One run per configuration.** Model sampling is not seeded. Sent again with the same configuration, 14 of 80 fixed-prompt verdicts changed (`results/repeat_check.json`), which is about 1.3 points of standard deviation for a 500-question run (95% range 1.04 to 1.65, from a sample that is only half random; see above). The bootstrap intervals cover question sampling, not this run-to-run variance. A separate rerun of 100 Sonnet questions with `--effort high` (`results/sonnet_effort_check.json`) also changes the configuration, so it is not used as a noise estimate.
- **Timing is part of the metric.** The official 30 s budget includes the gold query. During the run, 11 of Sonnet's fixed-prompt queries and 4 of Haiku's hit the 30 s limit (`results/timeouts_during_run.json`); in the official per-question scoring, 1 of those 15 finished in time and was right. On a faster machine some of them could finish and a few verdicts could change. The pipeline's own decisions use the same 30 s limit: a candidate that times out is repaired, and a timed-out candidate never agrees with the other one, so another machine can repair or escalate different questions. Replaying both pipelines from the call cache with model calls disabled (`scripts/replay_check.py`, `results/replay_check.json`), 5 of 1,000 questions took a different path, all in the Haiku pipeline. In that replay one final verdict flipped (question 152, −0.2 points); replayed and scored again on its own, its answer was right, so the score did not change.
- **Repair on 0 rows is a benchmark assumption.** The pipeline treats an empty result as a failure and repairs it. That holds here because all 500 reference queries return rows (checked before scoring, `results/gold_check.json`), so an empty answer is always wrong on this benchmark. On a real database an empty answer can be the correct one.
- **Contamination cannot be ruled out.** Mini-Dev is drawn from the BIRD dev set, which has been public since 2023, so the models may have seen these questions or their reference SQL. That affects the published baselines and our runs in the same way. The 2026 update changed reference SQL and evidence, which makes memorized answers less useful, but it does not rule contamination out.
- **The pipeline was designed on the pilot, which is part of the 500.** There is no separate tuning split in Mini-Dev. The 450 non-pilot questions are reported separately for that reason.
- **A determinism bug was fixed during the full run.** The value-matching hints sorted equal-length phrases in Python's hash order, so the enriched prompt of some questions could differ between processes (a different subset of hints could survive the 15-line cap). After the fix, every question whose cached answer had been produced from a prompt that differs from today's code (47 for Sonnet, 38 for Haiku: the third session of each run in `results/summary_all.json`) was solved again. All 500 answers of both pipelines now come from the prompts the code generates, which a test checks across hash seeds.
- **Prices are list-price equivalents.** They are the `total_cost_usd` that Claude Code reports per call, including its own prompt caching. API prices with your own caching would differ.
- **SQLite only.** The MySQL and PostgreSQL splits need database servers and were not run.

## Run it

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
bash scripts/run_all.sh                           # or step by step:

python scripts/setup_data.py      # downloads ~0.8 GB, checks SHA-256/MD5, runs the official prompt validator
python scripts/check_gold.py      # the 500 gold queries must execute with 0 errors
python scripts/profile_dbs.py     # one-time column profiles (~5 min)
python scripts/run.py --base haiku --ids pilot    # 50-question pilot; --ids all for the 500
python scripts/report.py --run haiku --ids all    # ablation, calls, list price, official CLI cross-check
python scripts/official_per_question.py --run haiku   # per-question official verdicts
python scripts/seconds_per_question.py            # model seconds per question from the call ledgers
python scripts/timeouts_during_run.py             # queries that hit the 30 s limit during the runs
python scripts/summary.py                         # results/summary_all.json + the table above
python scripts/build_site_data.py                 # site/data/results.json for the results page
python scripts/repeat_check.py                    # score the same-config rerun (--generate makes 80 new calls)
python scripts/replay_check.py                    # replay both pipelines from the call cache, no model calls
python -m pytest -q
```

Models are called through Claude Code in headless mode (`claude -p` with no tools, no MCP servers and no user settings, `birdsql/llm.py`), so a Claude subscription is enough. Every call is cached under `runs/`, and an interrupted run resumes at the first unfinished question. A cross-process lock keeps at most 2 `claude -p` processes alive at once (`BIRDSQL_MAX_PROCS`). If `BIRDSQL_LOAD_FILE` points to a JSON file with `{"high": true}`, the runner pauses between questions until it turns false.

## Files

| Path | What |
|---|---|
| `birdsql/schema.py` | column profiles, enriched schema, BM25 column ranking, value matching |
| `birdsql/pipeline.py` | candidates, execution check, repair, vote, cascade |
| `birdsql/prompts.py` | our prompts and SQL extraction (the baseline uses the official prompt) |
| `scripts/official_per_question.py` | per-question verdicts from the official `execute_model()` |
| `scripts/score_official.py` | runs the unmodified official `evaluation_ex.py` / `evaluation_f1.py` command line |
| `scripts/repeat_check.py` | same-configuration rerun of the fixed prompt on 80 questions, and its scoring |
| `scripts/replay_check.py` | replays both pipelines from the call cache to see which decisions depend on timing |
| `scripts/seconds_per_question.py` | model seconds per question and stage, from the call ledgers |
| `scripts/timeouts_during_run.py` | which queries hit the 30 s limit during the runs, from the run records |
| `scripts/build_site_data.py` | copies the page's numbers from `results/` to `site/data/results.json` |
| `site/` | the results page (static HTML, CSS and JS; every number is read from `site/data/results.json`) |
| `results/summary_all.json` | the table above, with per-stage EX on the 450 non-pilot questions, paired step gains, the gain without the cascade and the gain on pilot and non-pilot questions |
| `results/repeat_check.json`, `results/repeat_check_sql.json` | the same-configuration rerun: verdicts, flip directions, the noise estimate with its range, and the new SQL |
| `results/replay_check.json` | questions whose path changed on replay, and the score effect |
| `results/seconds_per_question.json` | model seconds per question, per stage, and the totals of the whole study |
| `results/timeouts_during_run.json` | queries stopped by the 30 s limit during the runs, by pipeline and stage |
| `results/<run>_all.json` | per run: ablation, calls by model and stage, list price, vote statistics, latency, per-database EX |
| `results/<run>_all_official_per_question.json` | official verdict for every question and stage |
| `results/predictions/` | the SQL each stage produced for each question |
| `results/pilot_phase/` | the pilot reports as printed when the pipeline was frozen (earlier scorer, and before the determinism fix re-solved some pilot questions; kept as a record, superseded by the full run) |

## License

Code (everything under `birdsql/`, `scripts/`, `tests/` and `site/`): MIT, see [`LICENSE`](LICENSE). The predicted SQL in `results/predictions/` and `results/repeat_check_sql.json` is derived from BIRD Mini-Dev, which is [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), so it is shared under CC BY-SA 4.0; see [`LICENSE-DATA`](LICENSE-DATA) for the list of files, the source and what was changed. The repository contains no questions, evidence, reference SQL or databases; `scripts/setup_data.py` downloads them from the official sources.

Benchmark: Li et al., *Can LLM Already Serve as a Database Interface? A Big Bench for Large-Scale Database Grounded Text-to-SQLs*, NeurIPS 2023 (BIRD). Mini-Dev and its 2026 update: the BIRD team, [bird-bench/mini_dev](https://github.com/bird-bench/mini_dev) and the [dataset card](https://huggingface.co/datasets/birdsql/bird_mini_dev).
