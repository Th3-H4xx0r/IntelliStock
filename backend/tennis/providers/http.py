"""One way out to the network: a GET that returns parsed JSON."""
from __future__ import annotations

import random
import time

import requests

from tennis.providers import ProviderError

HEADERS = {"User-Agent": "tennis-forecast-reader/1", "Accept": "application/json"}


def get_json(url: str, params=None, timeout: float = 20, attempts: int = 3):
    """GET url and return its JSON. Retries timeouts, 429 and 5xx; raises ProviderError."""
    problem = "no attempt made"
    for attempt in range(attempts):
        if attempt:
            time.sleep(min(30.0, 2.0 ** attempt) * (0.5 + random.random()))
        try:
            response = requests.get(url, params=params, timeout=timeout, headers=HEADERS)
        except requests.RequestException as exc:
            problem = type(exc).__name__
            continue
        if response.status_code == 200:
            try:
                return response.json()
            except ValueError:
                problem = "body is not JSON"
                continue
        problem = f"HTTP {response.status_code}"
        if response.status_code != 429 and response.status_code < 500:
            break
    raise ProviderError(f"{url}: {problem}")
