"""Adzuna API client (country: France).

Docs: https://developer.adzuna.com/  - free tier is roughly 1,000 calls per month, so this
client counts its calls in a small usage file and stops before the limit.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from ..http import request_with_retry

log = logging.getLogger(__name__)

BASE_URL = "https://api.adzuna.com/v1/api/jobs/fr/search"
RESULTS_PER_PAGE = 50  # Adzuna's maximum


class AdzunaClient:
    name = "adzuna"

    def __init__(
        self,
        app_id: str,
        app_key: str,
        session,
        usage_file: Path,
        monthly_limit: int = 900,
        pause: float = 0.5,
        sleep=time.sleep,
    ):
        self.app_id, self.app_key = app_id, app_key
        self.session = session
        self.usage_file = Path(usage_file)
        self.monthly_limit = monthly_limit
        self.pause = pause
        self.sleep = sleep

    # ---- monthly call budget ----
    def _month(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m")

    def _calls_this_month(self) -> int:
        if not self.usage_file.exists():
            return 0
        data = json.loads(self.usage_file.read_text())
        return int(data["calls"]) if data.get("month") == self._month() else 0

    def _record_call(self) -> None:
        self.usage_file.parent.mkdir(parents=True, exist_ok=True)
        calls = self._calls_this_month() + 1
        self.usage_file.write_text(json.dumps({"month": self._month(), "calls": calls}))

    # ---- search ----
    def search(
        self, keyword: str, max_pages: int = 2, days: int | None = None
    ) -> Iterator[tuple[int, dict]]:
        """Yield (page_number, raw_json_response) for each page that contains results."""
        for page in range(1, max_pages + 1):
            if self._calls_this_month() >= self.monthly_limit:
                log.warning("Adzuna monthly call budget (%s) reached - stopping.", self.monthly_limit)
                return
            params = {
                "app_id": self.app_id,
                "app_key": self.app_key,
                "what": keyword,
                "results_per_page": RESULTS_PER_PAGE,
                "sort_by": "date",
                "content-type": "application/json",
            }
            if days:
                params["max_days_old"] = days
            resp = request_with_retry(self.session, "GET", f"{BASE_URL}/{page}", params=params)
            self._record_call()
            data = resp.json()
            results = data.get("results", [])
            if not results:
                return
            yield page, data
            if len(results) < RESULTS_PER_PAGE:
                return
            self.sleep(self.pause)

    @staticmethod
    def count(payload: dict) -> int:
        return len(payload.get("results", []))
