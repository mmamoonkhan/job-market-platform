# Job-Market Intelligence Platform (France, AI and data roles)

A data + AI pipeline that collects job postings from official APIs, cleans and stores them, extracts skills, matches a CV to postings with embeddings, and answers questions about the market with an LLM (RAG).

> **Status:** work in progress. Step 1 (Collect) is done.

## Pipeline

| Step | What it does | Status |
|---|---|---|
| 1. Collect | Daily calls to the France Travail and Adzuna APIs, raw responses stored untouched | done |
| 2. Clean | Map both sources to one schema, remove duplicates, normalise salaries | next |
| 3. Validate | Automated data-quality tests before loading into DuckDB | |
| 4. Enrich | Skill extraction, role family and seniority tags | |
| 5. Embed | Multilingual embeddings in a vector index | |
| 6. Match | CV-to-job scoring with matched and missing skills | |
| 7. Analyse | Dashboard: skills, trends, cities, salaries | |
| 8. Ask | RAG assistant over the postings | |
| 9. Write | Cover-letter drafts | |
| 10. Run | FastAPI, Streamlit, Docker Compose, CI | |

## Step 1: Collect

### Setup

```bash
python3 -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                # then fill in your API keys
```

API keys (both free):
- **Adzuna:** https://developer.adzuna.com/ -> create an application -> `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`
- **France Travail:** https://francetravail.io/ -> create an application, subscribe it to the "Offres d'emploi" API -> `FT_CLIENT_ID`, `FT_CLIENT_SECRET`

You can start with only one of the two. Sources without credentials are skipped.

### Run

```bash
python -m jobplatform.ingest --max-pages 1          # small first test
python -m jobplatform.ingest                        # default: 2 pages per keyword
python -m jobplatform.ingest --days 2               # only the last 2 days (daily runs)
python -m jobplatform.ingest --source adzuna --keywords "data engineer" "MLOps"
```

### What you get

```
data/raw/<source>/<YYYY-MM-DD>/<keyword>_p01.json   # raw API responses, never modified
data/run_log.jsonl                                  # one line per source + keyword: pages, postings, status
data/adzuna_usage.json                              # monthly call counter (free tier ~1,000 calls)
```

The command exits with code 1 if zero postings were collected, so a scheduler can flag a broken run.

### Design choices
- Retries with backoff on rate limits (429) and server errors; error messages never contain API keys.
- A failed keyword is logged and does not stop the others.
- Adzuna calls are counted and the run stops before the monthly free-tier limit.

### Tests

```bash
pytest -q        # uses a fake HTTP session: no network or keys needed
```

## License

MIT

## Step 2 - Clean, dedupe, validate, load

```bash
python -m jobplatform.build
```

Reads every file in `data/raw/`, maps Adzuna and France Travail postings to one schema
(`jobplatform/clean.py`), removes duplicates (same title + company + city, accents, case and
"H/F" ignored), runs data-quality checks (`jobplatform/quality.py`) and loads the result into
`data/jobs.duckdb` (`jobplatform/warehouse.py`). Re-running is safe; `first_seen` / `last_seen`
track how long a posting stays online.

Query it:

```bash
python -c "import duckdb; print(duckdb.connect('data/jobs.duckdb').sql('SELECT city, COUNT(*) n FROM jobs GROUP BY 1 ORDER BY n DESC LIMIT 10'))"
```
