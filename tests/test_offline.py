"""Offline tests: no model calls. Tests that need the databases are skipped when data/ is absent."""
import json

import pytest

from birdsql import execute, paths, prompts, schema

HAS_DATA = paths.DB_ROOT.exists() and paths.QUESTIONS.exists()
needs_data = pytest.mark.skipif(not HAS_DATA, reason="run scripts/setup_data.py first")


def test_extract_last_sql_block():
    text = "Plan...\n```sql\nSELECT 1;\n```\nOn second thought:\n```sql\n-- final\nSELECT 2;\n```"
    assert prompts.extract_sql(text) == "SELECT 2"


def test_extract_without_fence():
    assert prompts.extract_sql("The query is: SELECT a FROM t WHERE b = 1;") == "SELECT a FROM t WHERE b = 1"
    assert prompts.extract_sql("") == ""


def test_question_block_matches_official_layout():
    q = {"evidence": "E", "question": "Q"}
    assert prompts.question_block(q) == "E\nQ"
    assert prompts.question_block({"evidence": "", "question": "Q"}) == "Q"


def test_tokens_split_camel_case_and_drop_stopwords():
    assert schema._tokens("NumTstTakr of the school_name") == ["num", "tst", "takr", "school", "name"]


@needs_data
def test_gold_executes_and_set_semantics():
    from birdsql import data, score
    q = data.questions()[0]
    res = execute.run(q["SQL"], q["db_id"])
    assert res.ok and res.rows
    # EX compares sets of rows: duplicates and order do not matter, column order does
    assert score.is_correct(0, q["SQL"] + " UNION ALL " + q["SQL"])
    assert not score.is_correct(0, "SELECT 1")


@needs_data
def test_execution_is_read_only():
    res = execute.run("CREATE TABLE x(a)", "toxicology")
    assert not res.ok and "readonly" in res.error.replace(" ", "").lower()


@needs_data
def test_value_matching_finds_lowercase_watermark():
    hits = schema.matched_values("card_games", "cards with the Abzan watermark")
    assert any(c == "watermark" and v == "abzan" for _, _, c, v in hits)


@needs_data
def test_fixed_prompts_are_the_official_ones():
    import hashlib
    digest = hashlib.sha256(paths.FIXED_PROMPTS.read_bytes()).hexdigest()
    assert digest == "b060ee9cb69be62a052f5e40367afeb2cf08f345f15ca318fd9a0f9bf52d53ef"


def test_results_files_have_no_machine_paths():
    for f in list(paths.RESULTS.rglob("*.json")) + [paths.ROOT / "README.md"]:
        if f.exists():
            text = f.read_text(encoding="utf-8")
            assert ":\\\\Users" not in text and ":/Users" not in text and "/home/" not in text, f


@needs_data
def test_pilot_is_fixed_and_covers_every_database():
    from birdsql import data
    ids = data.pilot_ids()
    assert len(ids) == 50 and ids == data.pilot_ids()
    assert len({data.questions()[i]["db_id"] for i in ids}) == 11


def test_vote_stage_counts_both_candidates_and_their_repairs():
    import sys
    sys.path.insert(0, str(paths.ROOT / "scripts"))
    from summary import stage_calls
    rep = {"n": 2, "calls": {"per_question": 3.0, "by_stage": {"A": 2, "B": 2, "B_repair": 1, "arbiter_sonnet": 1}}}
    assert stage_calls(rep, "A") == 1.0
    assert stage_calls(rep, "B_final") == 1.5
    assert stage_calls(rep, "vote") == 2.5
    assert stage_calls(rep, "final") == 3.0


@needs_data
def test_enriched_prompts_do_not_depend_on_the_hash_seed():
    """Prompts are cache keys: they must be byte-identical across processes (PYTHONHASHSEED varies)."""
    import os
    import subprocess
    import sys
    code = ("import hashlib; from birdsql import data, prompts; "
            "print(hashlib.sha256(''.join(prompts.enriched(q) for q in data.questions()).encode()).hexdigest())")
    outs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=paths.ROOT, check=True,
                           env={**os.environ, "PYTHONHASHSEED": str(seed)}).stdout for seed in (1, 2)}
    assert len(outs) == 1


@needs_data
@pytest.mark.skipif(not (paths.OFFICIAL / "evaluation" / "evaluation_ex.py").exists(), reason="official code not cloned")
def test_official_execute_model_verdicts():
    import sys
    sys.path.insert(0, str(paths.ROOT / "scripts"))
    from birdsql import data
    from official_per_question import verdicts
    q = data.questions()[0]
    db = str(paths.db_path(q["db_id"]))
    v = verdicts([{"i": 0, "pred": q["SQL"], "gold": q["SQL"], "db": db},
                  {"i": 1, "pred": "SELECT 1", "gold": q["SQL"], "db": db},
                  {"i": 2, "pred": "SELEC nonsense", "gold": q["SQL"], "db": db}])
    assert v == {0: 1, 1: 0, 2: 0}


def test_results_page_reads_the_same_numbers_as_results():
    """site/data/results.json must be a fresh copy of results/summary_all.json (run scripts/build_site_data.py)."""
    site = json.loads((paths.ROOT / "site" / "data" / "results.json").read_text(encoding="utf-8"))
    summ = json.loads((paths.RESULTS / "summary_all.json").read_text(encoding="utf-8"))
    assert site["rows"] == summ["rows"]
    assert site["published"] == summ["published_baselines"]
    readme = (paths.ROOT / "README.md").read_text(encoding="utf-8")
    for r in summ["rows"]:
        assert f"**{r['ex']:.1f}**" in readme
