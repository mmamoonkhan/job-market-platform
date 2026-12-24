"""Step 2 - Clean: turn raw Adzuna / France Travail postings into ONE common schema.

Every posting becomes a dict with exactly the keys in COLUMNS.  Missing values are None,
never an empty string, so the quality checks and SQL can rely on NULL.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Iterator

COLUMNS = [
    "job_id",        # "<source>:<source_id>"  - unique per source posting
    "source",        # adzuna | francetravail
    "source_id",
    "dedupe_key",    # same real-world job on different sources/keywords -> same key
    "title",
    "company",
    "city",
    "region",
    "department",
    "contract",      # permanent | contract | internship | apprenticeship | other | None
    "salary_min",    # yearly EUR, None if unknown
    "salary_max",
    "salary_is_predicted",
    "description",
    "posted_at",     # ISO date string YYYY-MM-DD
    "url",
]

_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


# ---------------------------------------------------------------- helpers
def clean_text(value) -> str | None:
    """Strip HTML tags/entities and collapse whitespace; empty -> None."""
    if value is None:
        return None
    text = html.unescape(_TAG_RE.sub(" ", str(value)))
    text = _SPACE_RE.sub(" ", text).strip()
    return text or None


def _fold(text: str | None) -> str:
    """lowercase, no accents, only letters/digits - used to compare postings."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text).encode(
        "ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


_GENDER_RE = re.compile(r"\b(h f|f h|m f|f m|m f d|h f x|h f d)\b")


def make_dedupe_key(title: str | None, company: str | None, city: str | None) -> str:
    folded_title = _SPACE_RE.sub(" ", _GENDER_RE.sub(
        " ", _fold(title))).strip()  # drop "H/F"
    raw = "|".join([folded_title, _fold(company), _fold(city)])
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _to_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def yearly_salary(low: float | None, high: float | None) -> tuple[float | None, float | None]:
    """Adzuna FR mixes yearly and monthly pay (apprentices/interns often show 450-1600 per month).
    Under 10,000 and at least 300 -> assume monthly, x12. Under 300 (hourly/daily) -> unknown.
    Any single value still outside 4,000-500,000 a year is dropped (e.g. min 65 next to max 75000)."""
    reference = high if high is not None else low
    if reference is None:
        return None, None
    if reference < 10_000:
        if reference < 300:
            return None, None
        low = low * 12 if low else None
        high = high * 12 if high else None

    def plausible(value):
        return value if value is not None and 4_000 <= value <= 500_000 else None

    return plausible(low), plausible(high)


def _to_date(value) -> str | None:
    """'2026-12-20T10:00:00Z' or '2026-12-20T10:00:00.000Z' -> '2026-12-20'."""
    if not value:
        return None
    text = str(value)[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def _contract(kind: str | None, time: str | None = None) -> str | None:
    text = _fold(f"{kind or ''} {time or ''}")
    if not text:
        return None
    if "apprenti" in text or "alternance" in text or "professionnalisation" in text:
        return "apprenticeship"
    if "stage" in text or "intern" in text:
        return "internship"
    if "cdi" in text or "permanent" in text or "indetermin" in text:
        return "permanent"
    if "cdd" in text or "determin" in text or "contract" in text or "interim" in text or "mission" in text:
        return "contract"
    return "other"


_CITY_NOISE_RE = re.compile(
    r"\s+(\d+\s*(e|er|eme)?\s*)?arrondissement.*$|\s+cedex.*$", re.IGNORECASE)


def clean_city(city: str | None) -> str | None:
    """'Paris 10E Arrondissement' / 'Lyon Cedex 03' -> 'Paris' / 'Lyon' (so sources match)."""
    if not city:
        return None
    return _CITY_NOISE_RE.sub("", city).strip() or None


def _finish(row: dict) -> dict:
    row["city"] = clean_city(row["city"])
    row["dedupe_key"] = make_dedupe_key(
        row["title"], row["company"], row["city"] or row.get("department"))
    return {col: row.get(col) for col in COLUMNS}


def adzuna_place(location: dict) -> tuple[str | None, str | None, str | None]:
    """Adzuna's area list is [country, region, department, city, district/suburb].
    The city is the 4th item when present; the last item can be a district, so don't use it.
    Only 3 levels = department only (Paris is both department and city)."""
    area = [clean_text(a) for a in (location.get("area") or [])]
    region = area[1] if len(area) > 1 else None
    department = area[2] if len(area) > 2 else None
    if len(area) >= 4:
        city = area[3]
    elif len(area) == 3 and department == "Paris":
        city = "Paris"
    else:
        city = None
    return city, region, department

# ---------------------------------------------------------------- Adzuna


def normalize_adzuna(raw: dict) -> dict | None:
    source_id = raw.get("id")
    if source_id is None:
        return None
    city, region, department = adzuna_place(raw.get("location") or {})
    predicted = str(raw.get("salary_is_predicted", "")).strip()
    salary_min, salary_max = yearly_salary(
        _to_float(raw.get("salary_min")), _to_float(raw.get("salary_max")))
    row = {
        "job_id": f"adzuna:{source_id}",
        "source": "adzuna",
        "source_id": str(source_id),
        "title": clean_text(raw.get("title")),
        "company": clean_text((raw.get("company") or {}).get("display_name")),
        "city": city,
        "region": region,
        "department": department,
        "contract": _contract(raw.get("contract_type"), raw.get("contract_time")),
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_is_predicted": predicted == "1" if predicted else None,
        "description": clean_text(raw.get("description")),
        "posted_at": _to_date(raw.get("created")),
        "url": raw.get("redirect_url"),
    }
    return _finish(row)


# ---------------------------------------------------------------- France Travail
_NUMBER_RE = re.compile(r"(\d[\d\s]*(?:[.,]\d+)?)")


def parse_ft_salary(label: str | None) -> tuple[float | None, float | None]:
    """Best-effort yearly EUR from texts like
    'Annuel de 45000.0 Euros à 55000.0 Euros sur 12.0 mois' or 'Mensuel de 3000 Euros'."""
    if not label:
        return None, None
    text = label.lower()
    numbers = []
    for match in _NUMBER_RE.finditer(text.split(" sur ")[0]):
        try:
            numbers.append(
                float(match.group(1).replace(" ", "").replace(",", ".")))
        except ValueError:
            pass
    if not numbers:
        return None, None
    low, high = numbers[0], numbers[1] if len(numbers) > 1 else numbers[0]
    months = 12.0
    month_match = re.search(r"sur\s+(\d+(?:[.,]\d+)?)\s*mois", text)
    if month_match:
        months = float(month_match.group(1).replace(",", "."))
    if "mensuel" in text:
        low, high = low * months, high * months
    elif "horaire" in text:
        low, high = low * 35 * 52, high * 35 * 52
    elif "annuel" not in text and low < 1000:  # unknown period, tiny number: don't guess
        return None, None
    return low, high


def normalize_francetravail(raw: dict) -> dict | None:
    source_id = raw.get("id")
    if source_id is None:
        return None
    place = raw.get("lieuTravail") or {}
    # e.g. "75 - PARIS 10E ARRONDISSEMENT"
    label = clean_text(place.get("libelle"))
    department = None
    if label and " - " in label:
        code, city = label.split(" - ", 1)
        department = code.strip() if code.strip().isdigit(
        ) or code.strip() in ("2A", "2B") else None
        city = city.title()
    else:
        city = label.title() if label else None
    low, high = parse_ft_salary((raw.get("salaire") or {}).get("libelle"))
    row = {
        "job_id": f"francetravail:{source_id}",
        "source": "francetravail",
        "source_id": str(source_id),
        "title": clean_text(raw.get("intitule")),
        "company": clean_text((raw.get("entreprise") or {}).get("nom")),
        "city": city,
        "region": None,
        "department": department,
        "contract": _contract(raw.get("typeContratLibelle") or raw.get("typeContrat")),
        "salary_min": low,
        "salary_max": high,
        "salary_is_predicted": False if low else None,
        "description": clean_text(raw.get("description")),
        "posted_at": _to_date(raw.get("dateCreation")),
        "url": (raw.get("origineOffre") or {}).get("urlOrigine"),
    }
    return _finish(row)


# ---------------------------------------------------------------- reading raw files
_NORMALIZERS = {
    "adzuna": ("results", normalize_adzuna),
    "francetravail": ("resultats", normalize_francetravail),
}


def iter_raw_postings(data_dir: Path) -> Iterator[tuple[dict, str]]:
    """Yield (clean_row, seen_date) for every posting in data/raw/**.json.

    seen_date is the folder date (when we collected it) - used for first_seen/last_seen.
    Unreadable files and postings that can't be normalised are skipped, not fatal.
    """
    for source, (list_key, normalize) in _NORMALIZERS.items():
        for path in sorted((data_dir / "raw" / source).glob("*/*.json")):
            seen = path.parent.name
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            for raw in payload.get(list_key) or []:
                row = normalize(raw)
                if row:
                    yield row, seen


def dedupe(rows: list[dict]) -> list[dict]:
    """Keep one row per dedupe_key. Prefer the row with the longer description,
    then one that has a salary, then Adzuna/France Travail order of arrival."""
    best: dict[str, dict] = {}
    for row in rows:
        key = row["dedupe_key"]
        current = best.get(key)
        if current is None or _score(row) > _score(current):
            best[key] = row
    return list(best.values())


def _score(row: dict) -> tuple:
    return (len(row.get("description") or ""), row.get("salary_min") is not None)
