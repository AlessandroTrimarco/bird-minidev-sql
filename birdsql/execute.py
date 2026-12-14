"""Read-only SQLite execution with a wall-clock timeout (sqlite progress handler, no threads)."""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field

from . import paths


@dataclass
class ExecResult:
    ok: bool
    rows: list = field(default_factory=list)
    error: str = ""
    seconds: float = 0.0
    truncated: bool = False

    @property
    def key(self):
        """What the official EX metric compares: the SET of returned rows."""
        if not self.ok:
            return None
        return frozenset(self.rows)


def run(sql: str, db_id: str, timeout: float = 30.0, max_rows: int = 100_000) -> ExecResult:
    uri = paths.db_path(db_id).as_uri() + "?mode=ro"
    t0 = time.monotonic()
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    deadline = t0 + timeout
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    try:
        cur = conn.cursor()
        cur.execute(sql)
        rows = cur.fetchmany(max_rows + 1)
        truncated = len(rows) > max_rows
        return ExecResult(True, rows[:max_rows], "", time.monotonic() - t0, truncated)
    except sqlite3.OperationalError as e:
        msg = "timeout" if time.monotonic() > deadline else str(e)
        return ExecResult(False, [], msg, time.monotonic() - t0)
    except Exception as e:  # noqa: BLE001 - any failure is a failed candidate
        return ExecResult(False, [], f"{type(e).__name__}: {e}", time.monotonic() - t0)
    finally:
        conn.close()


def preview(res: ExecResult, n: int = 8, width: int = 60) -> str:
    """Small text rendering of a result for prompts."""
    if not res.ok:
        return f"ERROR: {res.error}"
    if not res.rows:
        return "(0 rows)"
    lines = [f"({len(res.rows)}{'+' if res.truncated else ''} rows)"]
    for row in res.rows[:n]:
        cells = [str(c)[:width] for c in row]
        lines.append(" | ".join(cells))
    if len(res.rows) > n:
        lines.append("...")
    return "\n".join(lines)
