"""Step 2+3 - Clean, dedupe, validate and load everything in data/raw into DuckDB.

    python -m jobplatform.build

Safe to re-run: the same raw files give the same table (no duplicates).
Exit code 1 if the quality checks find problems.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import defaultdict
from pathlib import Path

from .clean import COLUMNS, dedupe, iter_raw_postings
from .config import load_settings
from .quality import check_rows, fill_rates
from .warehouse import connect, upsert_jobs

log = logging.getLogger("jobplatform.build")


def run_build(data_dir: Path) -> int:
    by_day: dict[str, list[dict]] = defaultdict(list)
    total_raw = 0
    for row, seen in iter_raw_postings(data_dir):
        by_day[seen].append(row)
        total_raw += 1
    if not total_raw:
        log.error("No raw postings found in %s/raw - run the ingestion first.", data_dir)
        return 1

    # same job collected on several days: keep every day's row, later days win on conflict
    all_rows: list[dict] = []
    con = connect(data_dir / "jobs.duckdb")
    inserted = updated = 0
    for day in sorted(by_day):
        unique_ids = {}
        for row in by_day[day]:
            unique_ids[row["job_id"]] = row  # same posting from several keywords
        day_rows = dedupe(list(unique_ids.values()))  # same job on several sources
        i, u = upsert_jobs(con, day_rows, day)
        inserted += i
        updated += u
        all_rows = day_rows

    count = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    problems = check_rows(all_rows)
    rates = fill_rates(all_rows, COLUMNS)

    log.info("Raw postings read:        %d", total_raw)
    log.info("Jobs inserted / updated:  %d / %d", inserted, updated)
    log.info("Jobs in database now:     %d", count)
    log.info("Fill rate (latest day):   %s", ", ".join(f"{c} {rates[c]:.0%}" for c in
             ("company", "city", "contract", "salary_min", "description", "posted_at")))
    if problems:
        log.warning("%d quality problems, first 10:", len(problems))
        for line in problems[:10]:
            log.warning("  %s", line)
        return 1
    log.info("Quality checks: all passed")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    return run_build(load_settings().data_dir)


if __name__ == "__main__":
    sys.exit(main())
