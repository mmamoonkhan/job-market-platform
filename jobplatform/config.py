"""Settings loaded from environment variables (optionally from a local .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:  # .env support is optional
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

DEFAULT_KEYWORDS = [
    "data engineer",
    "machine learning engineer",
    "data scientist",
    "LLM engineer",
    "MLOps",
    "AI engineer",
]


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    adzuna_app_id: str | None
    adzuna_app_key: str | None
    adzuna_monthly_limit: int  # free tier is about 1,000 calls/month; we stop earlier
    ft_client_id: str | None
    ft_client_secret: str | None
    pause_seconds: float  # polite delay between API calls

    @property
    def has_adzuna(self) -> bool:
        return bool(self.adzuna_app_id and self.adzuna_app_key)

    @property
    def has_francetravail(self) -> bool:
        return bool(self.ft_client_id and self.ft_client_secret)


def load_settings() -> Settings:
    return Settings(
        data_dir=Path(os.getenv("JOBS_DATA_DIR", "data")),
        adzuna_app_id=os.getenv("ADZUNA_APP_ID") or None,
        adzuna_app_key=os.getenv("ADZUNA_APP_KEY") or None,
        adzuna_monthly_limit=int(os.getenv("ADZUNA_MONTHLY_LIMIT", "900")),
        ft_client_id=os.getenv("FT_CLIENT_ID") or None,
        ft_client_secret=os.getenv("FT_CLIENT_SECRET") or None,
        pause_seconds=float(os.getenv("API_PAUSE_SECONDS", "0.5")),
    )
