"""Ingestion tests with a fake HTTP session: no network and no API keys needed."""

import json

import pytest
import requests

from jobplatform.config import Settings
from jobplatform.http import IngestionError, request_with_retry
from jobplatform.ingest import main, run_ingestion
from jobplatform.sources.adzuna import AdzunaClient
from jobplatform.sources.francetravail import FranceTravailClient


class FakeResponse:
    def __init__(self, status=200, data=None, headers=None):
        self.status_code = status
        self._data = data if data is not None else {}
        self.headers = headers or {}
        self.text = json.dumps(self._data)

    def json(self):
        return self._data


class FakeSession:
    """Returns queued responses in order and remembers every request."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def settings(tmp_path, **over):
    base = dict(
        data_dir=tmp_path, adzuna_app_id="id", adzuna_app_key="key", adzuna_monthly_limit=900,
        ft_client_id="cid", ft_client_secret="secret", pause_seconds=0,
    )
    base.update(over)
    return Settings(**base)


def adzuna_page(n):
    return {"count": 999, "results": [{"id": str(i), "title": f"job {i}"} for i in range(n)]}


def ft_page(n):
    return {"resultats": [{"id": f"FT{i}", "intitule": f"offre {i}"} for i in range(n)]}


# ---------------------------------------------------------------- http helper
def test_retries_on_429_then_succeeds():
    session = FakeSession([FakeResponse(429, headers={"Retry-After": "2"}), FakeResponse(200, {"ok": 1})])
    delays = []
    resp = request_with_retry(session, "GET", "http://x", sleep=delays.append)
    assert resp.status_code == 200 and delays == [2.0]


def test_retries_network_errors_then_gives_up():
    session = FakeSession([requests.ConnectionError()] * 3)
    with pytest.raises(IngestionError, match="after 3 attempts"):
        request_with_retry(session, "GET", "http://x", retries=2, sleep=lambda s: None)


def test_non_retryable_error_fails_fast_and_hides_secrets():
    session = FakeSession([FakeResponse(401, {"error": "bad key"})])
    with pytest.raises(IngestionError) as err:
        request_with_retry(session, "GET", "http://x", params={"app_key": "SECRET"}, sleep=lambda s: None)
    assert "SECRET" not in str(err.value) and len(session.calls) == 1


# -------------------------------------------------------------------- Adzuna
def test_adzuna_paginates_until_short_page(tmp_path):
    session = FakeSession([FakeResponse(200, adzuna_page(50)), FakeResponse(200, adzuna_page(7))])
    client = AdzunaClient("id", "key", session, tmp_path / "usage.json", pause=0, sleep=lambda s: None)
    pages = list(client.search("data engineer", max_pages=5, days=2))
    assert [p for p, _ in pages] == [1, 2]
    first_params = session.calls[0][2]["params"]
    assert first_params["what"] == "data engineer" and first_params["max_days_old"] == 2
    assert first_params["results_per_page"] == 50


def test_adzuna_stops_at_monthly_budget(tmp_path):
    session = FakeSession([FakeResponse(200, adzuna_page(50))] * 5)
    client = AdzunaClient("id", "key", session, tmp_path / "usage.json", monthly_limit=2,
                          pause=0, sleep=lambda s: None)
    list(client.search("mlops", max_pages=5))
    assert len(session.calls) == 2  # budget of 2 calls respected


# ------------------------------------------------------------- France Travail
def test_francetravail_gets_token_and_pages_with_206(tmp_path):
    session = FakeSession([
        FakeResponse(200, {"access_token": "TOKEN", "expires_in": 1499}),
        FakeResponse(206, ft_page(150)),
        FakeResponse(200, ft_page(20)),
    ])
    client = FranceTravailClient("cid", "secret", session, pause=0, sleep=lambda s: None)
    pages = list(client.search("data scientist", max_pages=5))
    assert [p for p, _ in pages] == [1, 2]
    token_call, first, second = session.calls
    assert token_call[0] == "POST" and token_call[2]["data"]["scope"] == "api_offresdemploiv2 o2dsoffre"
    assert first[2]["params"]["range"] == "0-149" and second[2]["params"]["range"] == "150-299"
    assert first[2]["headers"]["Authorization"] == "Bearer TOKEN"


def test_francetravail_204_means_no_results():
    session = FakeSession([FakeResponse(200, {"access_token": "T", "expires_in": 1499}), FakeResponse(204)])
    client = FranceTravailClient("cid", "secret", session, pause=0, sleep=lambda s: None)
    assert list(client.search("nothing")) == []


# --------------------------------------------------------------- orchestrator
def test_run_ingestion_saves_raw_files_and_log(tmp_path):
    session = FakeSession([FakeResponse(200, adzuna_page(3))])
    summaries = run_ingestion(settings(tmp_path), ["adzuna"], ["data engineer"], 2, None, session=session)

    assert summaries[0]["postings"] == 3 and summaries[0]["status"] == "ok"
    raw_files = list((tmp_path / "raw" / "adzuna").rglob("*.json"))
    assert len(raw_files) == 1 and raw_files[0].name == "data-engineer_p01.json"
    assert json.loads(raw_files[0].read_text()) == adzuna_page(3)  # stored untouched
    log_lines = (tmp_path / "run_log.jsonl").read_text().strip().splitlines()
    assert json.loads(log_lines[0])["postings"] == 3


def test_failed_query_is_logged_and_does_not_stop_other_keywords(tmp_path):
    session = FakeSession([FakeResponse(401, {"error": "nope"}), FakeResponse(200, adzuna_page(2))])
    summaries = run_ingestion(settings(tmp_path), ["adzuna"], ["bad", "good"], 1, None, session=session)
    assert [s["status"] for s in summaries] == ["error", "ok"]
    assert summaries[1]["postings"] == 2


def test_main_returns_error_without_credentials(tmp_path, monkeypatch):
    for var in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY", "FT_CLIENT_ID", "FT_CLIENT_SECRET"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("JOBS_DATA_DIR", str(tmp_path))
    assert main([]) == 2
