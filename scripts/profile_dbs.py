"""Profile the 11 SQLite databases once (cached under runs/profile/)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from birdsql import schema  # noqa: E402

DBS = ["debit_card_specializing", "student_club", "thrombosis_prediction", "european_football_2", "formula_1",
       "superhero", "codebase_community", "card_games", "toxicology", "california_schools", "financial"]
for db in DBS:
    t = time.time()
    schema.profile_db(db)
    print(db, round(time.time() - t, 1), "s", len(schema.enriched_schema(db)), "chars")
