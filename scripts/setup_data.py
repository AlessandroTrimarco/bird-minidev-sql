"""Download and verify everything the benchmark needs (about 0.8 GB download, 1.5 GB on disk).

1. 2026 annotations + fixed baseline prompts from Hugging Face (birdsql/bird_mini_dev), SHA-256 checked and
   validated with the official validate_baseline_inference.py.
2. minidev.zip (SQLite databases), MD5 checked; only the SQLite part is extracted.
3. The official evaluation code (github.com/bird-bench/mini_dev) at a pinned commit.
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import paths  # noqa: E402

HF_BASE = "https://huggingface.co/datasets/birdsql/bird_mini_dev/resolve/main/"
HF_FILES = ["data/manifest.json"] + [f"data/mini_dev_{d}.jsonl" for d in ("sqlite", "mysql", "postgresql")] + \
    ["baseline_inference/README.md", "baseline_inference/prompt_template.txt", "baseline_inference/validate_baseline_inference.py"] + \
    [f"baseline_inference/mini_dev_{d}.jsonl" for d in ("sqlite", "mysql", "postgresql")] + \
    [f"baseline_inference/schemas/{d}.json" for d in ("sqlite", "mysql", "postgresql")]
ZIP_URL = "https://bird-bench.oss-cn-beijing.aliyuncs.com/minidev.zip"


def fetch(url: str, dest: Path) -> None:
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    print("downloading", url)
    urllib.request.urlretrieve(url, dest)


def digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    for f in HF_FILES:
        fetch(HF_BASE + f, paths.HF / f)
    assert digest(paths.QUESTIONS, "sha256") == paths.SQLITE_JSONL_SHA256, "SQLite annotations changed upstream"
    subprocess.run([sys.executable, str(paths.HF / "baseline_inference" / "validate_baseline_inference.py")], check=True)

    zpath = paths.DATA / "raw" / "zip" / "minidev.zip"
    fetch(ZIP_URL, zpath)
    assert digest(zpath, "md5") == paths.MINIDEV_ZIP_MD5, "minidev.zip checksum mismatch"
    if not paths.DB_ROOT.exists():
        with zipfile.ZipFile(zpath) as z:
            for info in z.infolist():
                if info.filename.startswith("minidev/MINIDEV/") and not info.is_dir():
                    z.extract(info, paths.DATA)

    if not paths.OFFICIAL.exists():
        subprocess.run(["git", "clone", "-q", "https://github.com/bird-bench/mini_dev.git", str(paths.OFFICIAL)], check=True)
    subprocess.run(["git", "-C", str(paths.OFFICIAL), "checkout", "-q", paths.MINI_DEV_COMMIT], check=True)
    print("data ready")


if __name__ == "__main__":
    main()
