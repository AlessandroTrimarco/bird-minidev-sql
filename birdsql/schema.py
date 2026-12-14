"""Schema linking without an LLM.

1. Profile every column once (row counts, NULL share, distinct count, most frequent values, min/max) and
   join the official database_description/*.csv column and value descriptions.
2. Render an enriched schema: the whole schema, each column with its description and real example values.
3. Per question, rank columns with BM25 over "table + column + description + value description" and find
   literal values from the question/evidence that actually occur in the database (case-insensitive),
   so the model can write `watermark = 'abzan'` instead of guessing 'Abzan'.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import sqlite3
from collections import Counter
from functools import lru_cache

from . import paths

PROFILE_DIR = paths.RUNS / "profile"
MAX_INDEXED_DISTINCT = 20_000
MAX_VALUE_LEN = 80


def _read_csv(path) -> list[dict]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    return list(csv.DictReader(io.StringIO(text)))


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _descriptions(db_id: str) -> dict[tuple[str, str], dict]:
    out = {}
    ddir = paths.DB_ROOT / db_id / "database_description"
    for f in sorted(ddir.glob("*.csv")):
        table = f.stem.lower()
        for row in _read_csv(f):
            col = (row.get("original_column_name") or "").strip()
            if not col:
                continue
            clean = lambda s: re.sub(r"\s+", " ", (s or "").strip())  # noqa: E731
            out[(table, col.lower())] = {
                "readable": clean(row.get("column_name")),
                "desc": clean(row.get("column_description")),
                "values": clean(row.get("value_description")),
            }
    return out


def profile_db(db_id: str) -> dict:
    """Profile a database (cached on disk). Read-only."""
    cache = PROFILE_DIR / f"{db_id}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    conn = sqlite3.connect(paths.db_path(db_id).as_uri() + "?mode=ro", uri=True)
    conn.text_factory = lambda b: b.decode("utf-8", errors="replace")
    descs = _descriptions(db_id)
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    prof = {"db_id": db_id, "tables": []}
    for t in tables:
        n = conn.execute(f"SELECT COUNT(*) FROM {_q(t)}").fetchone()[0]
        cols = conn.execute(f"PRAGMA table_info({_q(t)})").fetchall()
        fks = conn.execute(f"PRAGMA foreign_key_list({_q(t)})").fetchall()
        tinfo = {"name": t, "rows": n, "columns": [],
                 "foreign_keys": [{"from": fk[3], "table": fk[2], "to": fk[4]} for fk in fks]}
        for _, cname, ctype, _, _, pk in cols:
            qc = _q(cname)
            nulls, distinct = conn.execute(f"SELECT SUM({qc} IS NULL), COUNT(DISTINCT {qc}) FROM {_q(t)}").fetchone()
            top = conn.execute(f"SELECT {qc}, COUNT(*) c FROM {_q(t)} WHERE {qc} IS NOT NULL GROUP BY {qc} "
                               f"ORDER BY c DESC LIMIT 6").fetchall()
            mn, mx = conn.execute(f"SELECT MIN({qc}), MAX({qc}) FROM {_q(t)} WHERE {qc} IS NOT NULL").fetchone()
            types = [r[0] for r in conn.execute(f"SELECT DISTINCT typeof({qc}) FROM (SELECT {qc} FROM {_q(t)} "
                                                f"WHERE {qc} IS NOT NULL LIMIT 5000)")]
            if nulls:
                types.append("null")
            d = descs.get((t.lower(), cname.lower()), {})
            col = {"name": cname, "type": ctype, "pk": bool(pk), "null_share": round((nulls or 0) / n, 3) if n else 0,
                   "distinct": distinct, "top": [_short(v[0]) for v in top], "min": _short(mn), "max": _short(mx),
                   "stored_types": types, **d}
            textual = "text" in types or any(k in (ctype or "").upper() for k in ("CHAR", "TEXT", "CLOB"))
            if distinct and distinct <= MAX_INDEXED_DISTINCT and textual:
                vals = [r[0] for r in conn.execute(f"SELECT DISTINCT {qc} FROM {_q(t)} WHERE typeof({qc})='text'")]
                col["text_values"] = [v for v in vals if v and len(v) <= MAX_VALUE_LEN]
            tinfo["columns"].append(col)
        prof["tables"].append(tinfo)
    conn.close()
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(prof, ensure_ascii=False), encoding="utf-8")
    return prof


def _short(v, n: int = 40):
    if isinstance(v, bytes):
        return "<blob>"
    if isinstance(v, str) and len(v) > n:
        return v[:n] + "…"
    return v


def _fmt_vals(vals) -> str:
    return ", ".join(repr(v) for v in vals)


@lru_cache(maxsize=16)
def enriched_schema(db_id: str) -> str:
    prof = profile_db(db_id)
    out = []
    for t in prof["tables"]:
        out.append(f"TABLE {_q(t['name'])}  -- {t['rows']} rows")
        for c in t["columns"]:
            bits = [f"  {_q(c['name'])} {c['type'] or ''}{' PRIMARY KEY' if c['pk'] else ''}"]
            meta = []
            if c.get("readable") and c["readable"].lower() != c["name"].lower():
                meta.append(f"meaning: {c['readable']}")
            if c.get("desc") and c["desc"].lower() not in (c["name"].lower(), (c.get("readable") or "").lower()):
                meta.append(f"desc: {c['desc'][:160]}")
            if c.get("values"):
                meta.append(f"values: {c['values'][:220]}")
            meta.append(f"distinct={c['distinct']}" + (f", null={int(100 * c['null_share'])}%" if c["null_share"] else ""))
            if c["top"]:
                meta.append(f"e.g. {_fmt_vals(c['top'][:4])}")
            if c["distinct"] and c["distinct"] > 6 and c["min"] is not None and "text" not in c["stored_types"]:
                meta.append(f"range {c['min']}..{c['max']}")
            if len(c["stored_types"]) > 1:
                meta.append(f"stored as {'/'.join(c['stored_types'])}")
            out.append(bits[0] + "  -- " + "; ".join(meta))
        for fk in t["foreign_keys"]:
            out.append(f"  FOREIGN KEY ({_q(fk['from'])}) REFERENCES {_q(fk['table'])}({_q(fk['to']) if fk['to'] else '?'})")
        out.append("")
    return "\n".join(out)


# ---------- BM25 column ranking ----------

_STOP = set("a an the of in on for to and or is are was were be by with as at from that which who whom whose what "
            "how many much list give each all any their its it this these those than then there please show find "
            "return among per does do did has have had not no".split())


def _tokens(text: str) -> list[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "")
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP]


@lru_cache(maxsize=16)
def _column_docs(db_id: str):
    prof = profile_db(db_id)
    docs = []
    for t in prof["tables"]:
        for c in t["columns"]:
            text = " ".join([t["name"], c["name"], c.get("readable", ""), c.get("desc", ""), c.get("values", "")])
            docs.append(((t["name"], c["name"]), _tokens(text)))
    return docs


def bm25_columns(db_id: str, query: str, k: int = 12, k1: float = 1.2, b: float = 0.75):
    docs = _column_docs(db_id)
    n = len(docs)
    avg = sum(len(d) for _, d in docs) / n
    df = Counter(w for _, d in docs for w in set(d))
    q = _tokens(query)
    scored = []
    for key, d in docs:
        tf = Counter(d)
        s = 0.0
        for w in q:
            if w in tf:
                idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                s += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * len(d) / avg))
        if s > 0:
            scored.append((s, key))
    scored.sort(reverse=True)
    return [key for _, key in scored[:k]]


# ---------- literal value matching ----------

@lru_cache(maxsize=16)
def _value_index(db_id: str) -> dict[str, list[tuple[str, str, str]]]:
    idx: dict[str, list] = {}
    for t in profile_db(db_id)["tables"]:
        for c in t["columns"]:
            for v in c.get("text_values", []):
                key = v.strip().lower()
                if len(key) >= 2:
                    idx.setdefault(key, []).append((t["name"], c["name"], v))
    return idx


def matched_values(db_id: str, text: str, limit: int = 15):
    """Phrases (1-5 words, or quoted strings) of the question/evidence that equal a stored value, ignoring case."""
    idx = _value_index(db_id)
    words = re.findall(r"[\w'.\-/&]+", text)
    cands = set(m.strip() for m in re.findall(r"['\"‘“]([^'\"’”]{1,80})['\"’”]", text))
    for n in range(1, 6):
        for i in range(len(words) - n + 1):
            cands.add(" ".join(words[i:i + n]).strip(".,;:?!'\""))
    hits = []
    for phrase in sorted(cands, key=lambda p: (-len(p), p)):  # longest first; ties alphabetical (stable across runs)
        key = phrase.lower()
        if len(key) < 3 or key in _STOP or key.isdigit():
            continue
        for t, c, v in idx.get(key, [])[:4]:
            hits.append((phrase, t, c, v))
    seen, out = set(), []
    for h in hits:
        if (h[1], h[2], h[3]) not in seen:
            seen.add((h[1], h[2], h[3]))
            out.append(h)
    return out[:limit]


def question_hints(db_id: str, question: str, evidence: str) -> str:
    prof = profile_db(db_id)
    cols = {(t["name"], c["name"]): c for t in prof["tables"] for c in t["columns"]}
    lines = ["Columns most related to the question (keyword ranking, may be incomplete):"]
    for key in bm25_columns(db_id, question + " " + evidence):
        c = cols[key]
        detail = [x for x in (c.get("desc"), c.get("values")) if x]
        lines.append(f"- {_q(key[0])}.{_q(key[1])}: {' | '.join(detail)[:400]}"
                     + (f" e.g. {_fmt_vals(c['top'][:6])}" if c["top"] else ""))
    vals = matched_values(db_id, question + " " + evidence)
    if vals:
        lines.append("")
        lines.append("Phrases from the question that occur as stored values (exact spelling/case shown):")
        for phrase, t, c, v in vals:
            lines.append(f"- \"{phrase}\" -> {_q(t)}.{_q(c)} = {v!r}")
    return "\n".join(lines)
