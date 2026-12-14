"""Claude through the Claude Code CLI: headless `claude -p`, no tools, no MCP servers, no user settings.

Every call is appended to a JSONL ledger (model, seconds, tokens, ok) so each run reports its own
call count and wall time. A cross-process slot lock caps concurrent `claude -p` processes (default 2),
because the subscription is shared with other work.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import paths

MAX_PROCS = int(os.environ.get("BIRDSQL_MAX_PROCS", "2"))
_LEDGER_LOCK = threading.Lock()
LEDGER: Path | None = None  # set by the runner


class LLMError(RuntimeError):
    pass


@contextmanager
def _slot():
    """Hold one of MAX_PROCS lock files (msvcrt/fcntl) so all runners together stay under the cap."""
    lockdir = paths.RUNS / ".slots"
    lockdir.mkdir(parents=True, exist_ok=True)
    while True:
        for i in range(MAX_PROCS):
            f = open(lockdir / f"slot{i}.lock", "a+")
            try:
                _lock(f)
            except OSError:
                f.close()
                continue
            try:
                yield
            finally:
                _unlock(f)
                f.close()
            return
        time.sleep(0.5)


if os.name == "nt":
    import msvcrt

    def _lock(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(f):
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(f):
        fcntl.flock(f, fcntl.LOCK_UN)


def _log(entry: dict) -> None:
    if LEDGER is None:
        return
    with _LEDGER_LOCK:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with LEDGER.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")


def _call(prompt: str, model: str, system: str, effort: str | None, schema: dict | None,
          timeout: int, tag: str) -> dict:
    args = ["claude", "-p", "--setting-sources", "", "--tools", "", "--strict-mcp-config",
            "--model", model, "--output-format", "json", "--system-prompt", system]
    if effort:
        args += ["--effort", effort]
    if schema is not None:
        args += ["--json-schema", json.dumps(schema)]
    last_err = ""
    for attempt in range(3):
        t_wait = time.monotonic()
        with _slot():
            t0 = time.monotonic()
            waited = t0 - t_wait
            with tempfile.TemporaryDirectory() as tmp:  # empty cwd: nothing of the caller's leaks in
                try:
                    r = subprocess.run(args, input=prompt, capture_output=True, text=True, encoding="utf8",
                                       cwd=tmp, timeout=timeout)
                    rc, out_s, err_s = r.returncode, r.stdout, r.stderr
                except subprocess.TimeoutExpired:
                    rc, out_s, err_s = -9, "", "timeout"
            secs = time.monotonic() - t0
        out = {}
        if rc == 0:
            try:
                out = json.loads(out_s)
            except json.JSONDecodeError:
                out = {"is_error": True, "result": out_s[:300]}
        ok = rc == 0 and not out.get("is_error") and (schema is None or out.get("structured_output") is not None)
        usage = out.get("usage") or {}
        _log({"tag": tag, "model": model, "effort": effort, "ok": ok, "attempt": attempt, "seconds": round(secs, 2), "slot_wait_seconds": round(waited, 2),
              "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
              "thinking_tokens": (usage.get("output_tokens_details") or {}).get("thinking_tokens"),
              "list_cost_usd": out.get("total_cost_usd"),
              "t": time.strftime("%Y-%m-%dT%H:%M:%S")})
        if ok:
            return out
        last_err = f"rc={rc} {err_s[:200]} {str(out.get('result'))[:200]}"
        time.sleep(5 * (attempt + 1))
    raise LLMError(last_err)


def complete_text(prompt: str, model: str, system: str = "", effort: str | None = None,
                  timeout: int = 600, tag: str = "") -> str:
    return _call(prompt, model, system, effort, None, timeout, tag).get("result", "")


def complete_json(prompt: str, schema: dict, model: str, system: str = "", effort: str | None = None,
                  timeout: int = 600, tag: str = "") -> dict:
    schema = {**schema, "additionalProperties": False}
    return _call(prompt, model, system, effort, schema, timeout, tag)["structured_output"]
