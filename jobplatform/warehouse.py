"""Load cleaned rows into DuckDB (one file: data/jobs.duckdb).

jobs table = one row per job_id, with first_seen / last_seen so we can tell
new postings from ones that are still online (and later: from ones that disappeared).
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from .clean import COLUMNS

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id VARCHAR PRIMARY KEY,
    source VARCHAR,
    source_id VARCHAR,
    dedupe_key VARCHAR,
    title VARCHAR,
    company VARCHAR,
    city VARCHAR,
    region VARCHAR,
    department VARCHAR,
    contract VARCHAR,
    salary_min DOUBLE,
    salary_max DOUBLE,
    salary_is_predicted BOOLEAN,
    description VARCHAR,
    posted_at DATE,
    url VARCHAR,
    first_seen DATE,
    last_seen DATE
)
"""


def connect(db_path: Path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    con.execute(SCHEMA)
    return con


def upsert_jobs(con, rows: list[dict], seen_date: str) -> tuple[int, int]:
    """Insert new jobs, refresh existing ones. Returns (inserted, updated)."""
    inserted = updated = 0
    cols = ", ".join(COLUMNS)
    marks = ", ".join("?" for _ in COLUMNS)
    set_clause = ", ".join(f"{c} = ?" for c in COLUMNS if c != "job_id")
    for row in rows:
        exists = con.execute("SELECT 1 FROM jobs WHERE job_id = ?", [
                             row["job_id"]]).fetchone()
        if exists:
            values = [row[c] for c in COLUMNS if c != "job_id"]
            con.execute(
                f"UPDATE jobs SET {set_clause}, last_seen = GREATEST(last_seen, ?) WHERE job_id = ?",
                values + [seen_date, row["job_id"]],
            )
            updated += 1
        else:
            con.execute(
                f"INSERT INTO jobs ({cols}, first_seen, last_seen) VALUES ({marks}, ?, ?)",
                [row[c] for c in COLUMNS] + [seen_date, seen_date],
            )
            inserted += 1
    return inserted, updated
