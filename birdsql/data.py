from __future__ import annotations

import json
from functools import lru_cache

from . import paths


@lru_cache(maxsize=1)
def questions() -> list[dict]:
    rows = [json.loads(l) for l in paths.QUESTIONS.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert [r["question_id"] for r in rows] == list(range(500)), "expected question ids 0-499"
    return rows


@lru_cache(maxsize=1)
def fixed_prompts() -> dict[int, str]:
    out = {}
    for line in paths.FIXED_PROMPTS.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out[r["question_id"]] = r["prompt"]
    return out


def pilot_ids(n: int = 50, seed: int = 7) -> list[int]:
    """A fixed, stratified-by-database sample so the pilot looks like the full set."""
    import random

    rng = random.Random(seed)
    by_db: dict[str, list[int]] = {}
    for r in questions():
        by_db.setdefault(r["db_id"], []).append(r["question_id"])
    total = sum(len(v) for v in by_db.values())
    picked: list[int] = []
    for db, ids in sorted(by_db.items()):
        k = max(1, round(n * len(ids) / total))
        picked += rng.sample(ids, k)
    rng.shuffle(picked)
    return sorted(picked[:n])
