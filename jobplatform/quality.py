"""Data-quality checks on cleaned rows. Each check returns a list of problems (empty = ok)."""

from __future__ import annotations

from datetime import date

REQUIRED = ["job_id", "source", "title", "url"]
SALARY_MIN, SALARY_MAX = 4_000, 500_000  # yearly EUR sanity range


def check_rows(rows: list[dict], today: date | None = None) -> list[str]:
    today = today or date.today()
    problems: list[str] = []
    seen_ids: set[str] = set()
    for row in rows:
        jid = row.get("job_id", "?")
        for col in REQUIRED:
            if not row.get(col):
                problems.append(f"{jid}: missing {col}")
        if jid in seen_ids:
            problems.append(f"{jid}: duplicate job_id")
        seen_ids.add(jid)
        low, high = row.get("salary_min"), row.get("salary_max")
        if low is not None and high is not None and low > high:
            problems.append(f"{jid}: salary_min {low} > salary_max {high}")
        for label, value in (("salary_min", low), ("salary_max", high)):
            if value is not None and not SALARY_MIN <= value <= SALARY_MAX:
                problems.append(
                    f"{jid}: {label} {value} outside {SALARY_MIN}-{SALARY_MAX}")
        posted = row.get("posted_at")
        if posted and posted > today.isoformat():
            problems.append(f"{jid}: posted_at {posted} is in the future")
    return problems


def fill_rates(rows: list[dict], columns: list[str]) -> dict[str, float]:
    """Share of rows (0-1) that have a value, per column."""
    if not rows:
        return {col: 0.0 for col in columns}
    return {col: sum(1 for r in rows if r.get(col) is not None) / len(rows) for col in columns}
