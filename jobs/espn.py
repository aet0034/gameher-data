"""ESPN API client with retry, 429 handling, and thread pool."""
import re
import time
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional
import requests
from jobs.config import (
    ESPN_USER_AGENT, CONCURRENCY, ESPN_RETRY_COUNT,
    ESPN_429_DELAY, ESPN_429_CONCURRENCY
)

logger = logging.getLogger(__name__)

WNBA_BASE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/wnba"
NWSL_BASE = "https://sports.core.api.espn.com/v2/sports/soccer/leagues/usa.nwsl"

_session = requests.Session()
_session.headers.update({"User-Agent": ESPN_USER_AGENT})
_concurrency = CONCURRENCY
_got_second_429 = False


def base_url(league: str) -> str:
    return WNBA_BASE if league == "wnba" else NWSL_BASE


def _get(url: str, params: dict | None = None) -> Optional[dict]:
    """GET with retry and 429 handling. Returns None on 404. Raises on persistent failure."""
    global _concurrency, _got_second_429
    for attempt in range(ESPN_RETRY_COUNT + 1):
        try:
            resp = _session.get(url, params=params, timeout=20)
            if resp.status_code == 404:
                return None
            if resp.status_code == 429:
                if _concurrency > ESPN_429_CONCURRENCY:
                    logger.warning(f"429 — pausing {ESPN_429_DELAY}s, dropping concurrency to {ESPN_429_CONCURRENCY}")
                    _concurrency = ESPN_429_CONCURRENCY
                    time.sleep(ESPN_429_DELAY)
                else:
                    _got_second_429 = True
                    raise RuntimeError(f"Second 429 on {url} — dataset step failed, puzzle step will use stored data")
                if attempt < ESPN_RETRY_COUNT:
                    continue
                raise RuntimeError(f"429 persists on {url}")
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            if attempt < ESPN_RETRY_COUNT:
                time.sleep(2 ** attempt)
                continue
            raise
    return None


def get(url: str, params: dict | None = None) -> Optional[dict]:
    return _get(url, params)


def extract_id_from_ref(ref: str) -> Optional[str]:
    """Extract the numeric/alphanumeric ID from an ESPN $ref URL."""
    match = re.search(r"/(\d+)(?:\?|$)", ref)
    return match.group(1) if match else None


def map_concurrent(fn, items: list, desc: str = "") -> list:
    """Run fn(item) for each item using the current concurrency limit."""
    results = [None] * len(items)
    with ThreadPoolExecutor(max_workers=_concurrency) as pool:
        futures = {pool.submit(fn, item): i for i, item in enumerate(items)}
        done = 0
        for future in as_completed(futures):
            i = futures[future]
            try:
                results[i] = future.result()
            except Exception as e:
                logger.error(f"{desc} item {i} failed: {e}")
                results[i] = None
            done += 1
            if done % 50 == 0:
                logger.info(f"  {desc}: {done}/{len(items)}")
    return results


def get_all_paginated(url: str, params: dict | None = None) -> list:
    """Fetch all items from a paginated ESPN endpoint (follows pageCount)."""
    params = dict(params or {})
    params.setdefault("limit", 1000)
    data = get(url, params)
    if not data:
        return []
    items = list(data.get("items", []))
    total_pages = data.get("pageCount", 1)
    for page in range(2, total_pages + 1):
        p = dict(params)
        p["page"] = page
        more = get(url, p)
        if more:
            items.extend(more.get("items", []))
    return items
