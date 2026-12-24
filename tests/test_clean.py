import json
from datetime import date

import duckdb

from jobplatform.build import run_build
from jobplatform.clean import (
    COLUMNS,
    clean_text,
    dedupe,
    make_dedupe_key,
    normalize_adzuna,
    normalize_francetravail,
    parse_ft_salary,
    yearly_salary,
)
from jobplatform.quality import check_rows, fill_rates
from jobplatform.warehouse import connect, upsert_jobs

ADZUNA = {
    "id": "5001",
    "title": "<b>Data Engineer</b> H/F",
    "company": {"display_name": "Société Générale"},
    "location": {"display_name": "Paris, Île-de-France", "area": ["France", "Île-de-France", "Paris"]},
    "description": "Build <p>pipelines</p> &amp; models.",
    "created": "2026-12-20T10:00:00Z",
    "redirect_url": "https://example.com/a",
    "salary_min": 50000.0,
    "salary_max": 60000.0,
    "salary_is_predicted": "0",
    "contract_type": "permanent",
    "contract_time": "full_time",
}

FT = {
    "id": "190XYZ",
    "intitule": "Data Engineer",
    "description": "Pipelines et modèles.",
    "dateCreation": "2026-12-21T08:30:00.000Z",
    "lieuTravail": {"libelle": "75 - PARIS 10E ARRONDISSEMENT"},
    "entreprise": {"nom": "Société Générale"},
    "typeContratLibelle": "Contrat à durée indéterminée",
    "salaire": {"libelle": "Annuel de 45000.0 Euros à 55000.0 Euros sur 12.0 mois"},
    "origineOffre": {"urlOrigine": "https://example.com/ft"},
}


def test_clean_text_strips_html_and_spaces():
    assert clean_text("  <b>Hi</b>\n there &amp; you ") == "Hi there & you"
    assert clean_text("   ") is None and clean_text(None) is None


def test_adzuna_normalised():
    row = normalize_adzuna(ADZUNA)
    assert list(row) == COLUMNS
    assert row["job_id"] == "adzuna:5001"
    assert row["title"] == "Data Engineer H/F"
    assert row["city"] == "Paris" and row["region"] == "Île-de-France"
    assert row["contract"] == "permanent"
    assert row["salary_min"] == 50000.0 and row["salary_is_predicted"] is False
    assert row["posted_at"] == "2026-12-20"
    assert row["description"] == "Build pipelines & models."


def test_adzuna_missing_fields_become_none():
    row = normalize_adzuna({"id": 1, "title": "X"})
    assert row["company"] is None and row["city"] is None and row["salary_min"] is None
    assert normalize_adzuna({"title": "no id"}) is None


def test_francetravail_normalised():
    row = normalize_francetravail(FT)
    assert row["job_id"] == "francetravail:190XYZ"
    assert row["city"] == "Paris"
    assert row["contract"] == "permanent"
    assert (row["salary_min"], row["salary_max"]) == (45000.0, 55000.0)
    assert row["posted_at"] == "2026-12-21"


def test_clean_city():
    from jobplatform.clean import clean_city

    assert clean_city("Paris 10E Arrondissement") == "Paris"
    assert clean_city("Marseille 2Eme Arrondissement") == "Marseille"
    assert clean_city("Lyon Cedex 03") == "Lyon"
    assert clean_city(
        "Saint-Denis") == "Saint-Denis" and clean_city(None) is None


def test_ft_salary_parsing():
    assert parse_ft_salary(
        "Annuel de 45000.0 Euros à 55000.0 Euros sur 12.0 mois") == (45000.0, 55000.0)
    assert parse_ft_salary(
        "Mensuel de 3000.0 Euros sur 12.0 mois") == (36000.0, 36000.0)
    assert parse_ft_salary(
        "Mensuel de 3000 Euros sur 13 mois") == (39000.0, 39000.0)
    assert parse_ft_salary("Selon profil") == (None, None)
    assert parse_ft_salary(None) == (None, None)


def test_same_job_on_two_sources_shares_dedupe_key():
    a, f = normalize_adzuna(ADZUNA), normalize_francetravail(FT)
    assert a["dedupe_key"] == f["dedupe_key"] != make_dedupe_key(
        "Other", "Société Générale", "Paris")
    # accents, case and punctuation don't matter
    assert make_dedupe_key("DATA  engineer!", "societe generale", "PARIS") == make_dedupe_key(
        "data engineer", "Société Générale", "Paris"
    )


def test_dedupe_keeps_richer_row():
    a, f = normalize_adzuna(ADZUNA), normalize_francetravail(FT)
    a["description"] = "short"
    f["description"] = "a much longer description of the job"
    kept = dedupe([a, f])
    assert len(kept) == 1 and kept[0]["source"] == "francetravail"


def test_quality_checks():
    good = normalize_adzuna(ADZUNA)
    assert check_rows([good], today=date(2026, 12, 24)) == []
    bad = dict(good, job_id="adzuna:9", title=None, salary_min=90000,
               salary_max=1000, posted_at="2030-01-01")
    problems = check_rows([good, bad, dict(good)], today=date(2026, 12, 24))
    text = " | ".join(problems)
    assert "missing title" in text and "salary_min" in text and "future" in text
    assert "duplicate job_id" in text
    assert fill_rates([good, bad], COLUMNS)["title"] == 0.5


def test_warehouse_upsert_keeps_first_seen(tmp_path):
    con = connect(tmp_path / "t.duckdb")
    row = normalize_adzuna(ADZUNA)
    assert upsert_jobs(con, [row], "2026-12-20") == (1, 0)
    row2 = dict(row, title="Senior Data Engineer")
    assert upsert_jobs(con, [row2], "2026-12-22") == (0, 1)
    first, last, title = con.execute(
        "SELECT first_seen, last_seen, title FROM jobs").fetchone()
    assert (str(first), str(last), title) == (
        "2026-12-20", "2026-12-22", "Senior Data Engineer")


def _write_raw(data_dir, source, day, name, payload):
    folder = data_dir / "raw" / source / day
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps(payload), encoding="utf-8")


def test_build_end_to_end_is_repeatable(tmp_path):
    _write_raw(tmp_path, "adzuna", "2026-12-23",
               "a_p01.json", {"results": [ADZUNA, ADZUNA]})
    _write_raw(tmp_path, "francetravail", "2026-12-23",
               "b_p01.json", {"resultats": [FT]})
    (tmp_path / "raw" / "adzuna" / "2026-12-23" /
     "broken.json").write_text("{not json")
    assert run_build(tmp_path) == 0
    assert run_build(tmp_path) == 0  # second run: no duplicates
    con = duckdb.connect(str(tmp_path / "jobs.duckdb"))
    # same posting twice + same job on two sources -> 2 job_ids, 1 kept after cross-source dedupe
    assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_build_without_raw_data_fails(tmp_path):
    assert run_build(tmp_path) == 1


def test_monthly_salaries_become_yearly():
    assert yearly_salary(500.0, 600.0) == (6000.0, 7200.0)
    assert yearly_salary(1500.0, None) == (18000.0, None)
    assert yearly_salary(50000.0, 60000.0) == (50000.0, 60000.0)
    assert yearly_salary(25.0, 30.0) == (None, None)
    assert yearly_salary(None, None) == (None, None)
