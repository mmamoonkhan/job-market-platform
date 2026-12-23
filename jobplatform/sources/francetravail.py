"""France Travail "Offres d'emploi v2" API client.

Register a free account and an application on https://francetravail.io, subscribe the
application to the "Offres d'emploi" API, and copy the client id and secret.

Auth is OAuth2 client credentials. Search results come in blocks of at most 150 offers
(`range=0-149`, `150-299`, ...). HTTP 200 = all results fit in this response, 206 = more
pages exist, 204 = no results.
"""

from __future__ import annotations

import logging
import time
from typing import Iterator

from ..http import request_with_retry

log = logging.getLogger(__name__)

TOKEN_URL = "https://entreprise.francetravail.fr/connexion/oauth2/access_token"
SEARCH_URL = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
SCOPE = "api_offresdemploiv2 o2dsoffre"
PAGE_SIZE = 150
MAX_INDEX = 1149  # the API does not return offers past index ~1149 for one search


class FranceTravailClient:
    name = "francetravail"

    def __init__(self, client_id: str, client_secret: str, session, pause: float = 0.5, sleep=time.sleep):
        self.client_id, self.client_secret = client_id, client_secret
        self.session = session
        self.pause = pause
        self.sleep = sleep
        self._token: str | None = None
        self._expires_at = 0.0

    def _access_token(self) -> str:
        if self._token and time.monotonic() < self._expires_at - 30:
            return self._token
        resp = request_with_retry(
            self.session,
            "POST",
            TOKEN_URL,
            params={"realm": "/partenaire"},
            data={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "scope": SCOPE,
            },
        )
        payload = resp.json()
        self._token = payload["access_token"]
        self._expires_at = time.monotonic() + int(payload.get("expires_in", 1500))
        return self._token

    def search(
        self, keyword: str, max_pages: int = 3, days: int | None = None
    ) -> Iterator[tuple[int, dict]]:
        """Yield (page_number, raw_json_response) for each page that contains results."""
        for page in range(max_pages):
            start = page * PAGE_SIZE
            if start > MAX_INDEX:
                return
            end = min(start + PAGE_SIZE - 1, MAX_INDEX)
            params = {"motsCles": keyword, "range": f"{start}-{end}"}
            if days:
                params["publieeDepuis"] = days  # accepted values: 1, 3, 7, 14, 31
            resp = request_with_retry(
                self.session,
                "GET",
                SEARCH_URL,
                params=params,
                headers={"Authorization": f"Bearer {self._access_token()}", "Accept": "application/json"},
            )
            if resp.status_code == 204:  # no content
                return
            data = resp.json()
            results = data.get("resultats", [])
            if not results:
                return
            yield page + 1, data
            if resp.status_code == 200 or len(results) < PAGE_SIZE:
                return  # 200 means this response already holds everything
            self.sleep(self.pause)

    @staticmethod
    def count(payload: dict) -> int:
        return len(payload.get("resultats", []))
