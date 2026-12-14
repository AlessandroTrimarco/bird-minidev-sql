"""Where everything lives, relative to the repository root (never absolute machine paths)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
HF = DATA / "raw" / "hf"
DB_ROOT = DATA / "minidev" / "MINIDEV" / "dev_databases"
QUESTIONS = HF / "data" / "mini_dev_sqlite.jsonl"
FIXED_PROMPTS = HF / "baseline_inference" / "mini_dev_sqlite.jsonl"
OFFICIAL = ROOT / "third_party" / "mini_dev"
RESULTS = ROOT / "results"
RUNS = ROOT / "runs"  # per-call cache and logs (gitignored)

# Pinned upstream artefacts.
MINI_DEV_COMMIT = "1c49a375e76c471e218564da3f4617513d33e371"
SQLITE_JSONL_SHA256 = "926af2a0d1b47e5d0d15a7aa8a34d4721007f4550a881555b6a89496b54a2606"
MINIDEV_ZIP_MD5 = "7beb6dab11e65f0fde563e644a1ea319"


def db_path(db_id: str) -> Path:
    return DB_ROOT / db_id / f"{db_id}.sqlite"
