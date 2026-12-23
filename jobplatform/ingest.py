"""Step 1 - Collect: fetch job postings and store every raw response untouched.

    python -m jobplatform.ingest                       # every source that has credentials
    python -m jobplatform.ingest --source adzuna --max-pages 1 --days 2
    python -m jobplatform.ingest --keywords "data engineer" "MLOps"

Raw files:  data/raw/<source>/<YYYY-MM-DD>/<keyword>_p<page>.json
Run log:    data/run_log.jsonl  (one JSON line per source + keyword)
Exit code 1 if a run collected zero postings, so a scheduler can flag it.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

from .config import DEFAULT_KEYWORDS, Settings, load_settings
from .http import IngestionError
from .sources.adzuna import AdzunaClient
from .sources.francetravail import FranceTravailClient

log = logging.getLogger("jobplatform.ingest")


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "query"


def save_raw(data_dir: Path, source: str, run_date: str, keyword: str, page: int, payload: dict) -> Path:
    folder = data_dir / "raw" / source / run_date
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{slugify(keyword)}_p{page:02d}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def append_log(data_dir: Path, record: dict) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    with (data_dir / "run_log.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def build_clients(settings: Settings, sources: list[str], session) -> list:
    clients = []
    if "adzuna" in sources:
        clients.append(
            AdzunaClient(
                settings.adzuna_app_id,
                settings.adzuna_app_key,
                session,
                usage_file=settings.data_dir / "adzuna_usage.json",
                monthly_limit=settings.adzuna_monthly_limit,
                pause=settings.pause_seconds,
            )
        )
    if "francetravail" in sources:
        clients.append(
            FranceTravailClient(
                settings.ft_client_id, settings.ft_client_secret, session, pause=settings.pause_seconds
            )
        )
    return clients


def run_ingestion(
    settings: Settings,
    sources: list[str],
    keywords: list[str],
    max_pages: int,
    days: int | None,
    session=None,
) -> list[dict]:
    """Fetch every keyword from every source. Returns one summary record per source+keyword."""
    session = session or requests.Session()
    run_date = datetime.now(timezone.utc).date().isoformat()
    summaries = []
    for client in build_clients(settings, sources, session):
        for keyword in keywords:
            started = datetime.now(timezone.utc).isoformat(timespec="seconds")
            record = {
                "source": client.name,
                "keyword": keyword,
                "started_at": started,
                "pages": 0,
                "postings": 0,
                "status": "ok",
                "error": None,
            }
            try:
                for page, payload in client.search(keyword, max_pages=max_pages, days=days):
                    save_raw(settings.data_dir, client.name, run_date, keyword, page, payload)
                    record["pages"] += 1
                    record["postings"] += client.count(payload)
            except IngestionError as exc:
                record["status"], record["error"] = "error", str(exc)
                log.error("%s / %s failed: %s", client.name, keyword, exc)
            append_log(settings.data_dir, record)
            summaries.append(record)
            log.info("%-13s %-27s %3d pages %5d postings %s",
                     client.name, keyword, record["pages"], record["postings"], record["status"])
    return summaries


def pick_sources(settings: Settings, requested: str) -> list[str]:
    available = [n for n, ok in (("adzuna", settings.has_adzuna), ("francetravail", settings.has_francetravail)) if ok]
    if requested == "all":
        return available
    if requested not in available:
        sys.exit(f"No credentials for '{requested}'. Fill them in your .env file (see .env.example).")
    return [requested]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Collect job postings and store raw API responses.")
    parser.add_argument("--source", choices=["all", "adzuna", "francetravail"], default="all")
    parser.add_argument("--keywords", nargs="+", default=DEFAULT_KEYWORDS)
    parser.add_argument("--max-pages", type=int, default=2, help="pages per keyword and source")
    parser.add_argument("--days", type=int, default=None, help="only postings from the last N days")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings()
    sources = pick_sources(settings, args.source)
    if not sources:
        log.error("No API credentials found. Copy .env.example to .env and fill it in.")
        return 2

    summaries = run_ingestion(settings, sources, args.keywords, args.max_pages, args.days)
    total = sum(s["postings"] for s in summaries)
    failures = sum(1 for s in summaries if s["status"] == "error")
    log.info("Done: %d postings, %d failed queries.", total, failures)
    if total == 0:
        log.error("Zero postings collected - check credentials, keywords and API status.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
