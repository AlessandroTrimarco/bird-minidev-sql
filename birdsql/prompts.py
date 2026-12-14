"""Prompts. The fixed-prompt baseline uses the official BIRD text byte-for-byte (baseline_inference/);
everything here is ours."""
from __future__ import annotations

import re

from . import schema

SYSTEM = "You are an expert data analyst who writes correct SQLite queries."

INSTRUCTIONS = """Instructions:
- Return exactly what the question asks for: the requested columns, in the order asked, and nothing extra (no helper columns such as ids or counts unless they are requested).
- Follow every detail of the requested output: rounding, ordering, ties, distinct values, units, percentages vs. ratios.
- Use stored values exactly as they appear in the data (check the example values and the matched phrases for spelling and case).
- In SQLite, integer / integer is integer division: multiply by 1.0 or CAST to REAL for ratios and averages of integers.
- Quote identifiers that contain spaces or special characters with double quotes or backticks.
- Think through the steps briefly, then give the final query in a single ```sql code block. Write exactly one SELECT (or WITH ... SELECT) statement."""


def question_block(q: dict) -> str:
    """Same question/evidence block as the official fixed prompt."""
    return (q["evidence"] + "\n" if q["evidence"] else "") + q["question"]


def context(q: dict) -> str:
    return (f"Database engine:\nSQLite\n\nDatabase schema (all tables and columns; descriptions come from the database "
            f"documentation, example values and counts from the data itself):\n{schema.enriched_schema(q['db_id'])}\n"
            f"Automatic hints for this question (keyword search; use only what is relevant):\n"
            f"{schema.question_hints(q['db_id'], q['question'], q['evidence'])}\n\n"
            f"Question:\n{question_block(q)}")


def enriched(q: dict) -> str:
    return f"Task: write one SQLite query that answers the question.\n\n{context(q)}\n\n{INSTRUCTIONS}"


def repair(q: dict, sql: str, problem: str) -> str:
    return (f"Task: fix a SQLite query.\n\n{context(q)}\n\nA previous attempt was:\n```sql\n{sql}\n```\n"
            f"Executing it on the database: {problem}\n\nFind the cause (wrong table or column, value spelling or case, "
            f"join path, type conversion, over-restrictive filter) and write a corrected query. If you are convinced the "
            f"query is already right, repeat it.\n\n{INSTRUCTIONS}")


def arbiter(q: dict, candidates: list[tuple[str, str]]) -> str:
    parts = []
    for i, (sql, prev) in enumerate(candidates, 1):
        parts.append(f"Candidate {i}:\n```sql\n{sql}\n```\nResult:\n{prev}\n")
    return (f"Task: several SQLite queries were written independently for the same question and they return "
            f"different results. Decide which one answers the question correctly, or write a better query if none does.\n\n"
            f"{context(q)}\n\n" + "\n".join(parts) +
            "\nCheck each candidate against the question: requested columns and their order, filters, joins, value "
            "spellings, aggregation level, ties, rounding, NULL handling. Then give the query you judge correct "
            "(copy a candidate verbatim if it is right).\n\n" + INSTRUCTIONS)


_BLOCK = re.compile(r"```(?:sql|sqlite)?\s*\n(.*?)```", re.S | re.I)


def extract_sql(text: str) -> str:
    """Last fenced code block; otherwise the last statement that starts with SELECT/WITH."""
    if not text:
        return ""
    blocks = [b.strip() for b in _BLOCK.findall(text) if b.strip()]
    if blocks:
        sql = blocks[-1]
    else:
        m = list(re.finditer(r"(?is)\b(WITH|SELECT)\b.*", text))
        sql = m[-1].group(0).strip() if m else ""
    lines = [l for l in sql.splitlines() if not l.strip().startswith("--")]
    return "\n".join(lines).strip().rstrip(";").strip()
