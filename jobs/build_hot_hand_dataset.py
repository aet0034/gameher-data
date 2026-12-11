"""Build / refresh the Hot Hand player dataset from ESPN APIs.

Run:  python -m jobs.build_hot_hand_dataset [--force]
      --force  refetch all players even if recently refreshed
"""
import argparse
import json
import logging
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from typing import Optional

from jobs import config, espn

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DATA_FILE = os.path.join(os.path.dirname(__file__), "..", "data", "hot_hand_players.json")
TEAMS_FILE = os.path.join(os.path.dirname(__file__), "..", "data", "hot_hand_teams.json")
REFRESH_SKIP_HOURS = 20


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_dob(raw: str | None) -> Optional[str]:
    """Normalise dateOfBirth to 'YYYY-MM-DD' (first 10 chars)."""
    if not raw:
        return None
    return raw[:10]


def _inches_to_int(val) -> Optional[int]:
    if val is None:
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def _stat_names_for_league(league: str) -> dict:
    """Map internal keys to ESPN stat names."""
    if league == "wnba":
        return {"gp": "gamesPlayed", "min": "minutes", "pts": "points", "reb": "rebounds", "ast": "assists"}
    else:
        return {"app": "appearances", "min": "minutes", "goals": "totalGoals", "ast": "goalAssists", "saves": "saves"}


def _has_games(season_stats: dict, league: str) -> bool:
    if league == "wnba":
        return (season_stats.get("gp") or 0) > 0
    else:
        return (season_stats.get("app") or 0) > 0


# ---------------------------------------------------------------------------
# ESPN fetchers
# ---------------------------------------------------------------------------

def _fetch_league_current_season(league: str) -> int:
    """Find the most recent season year with athletes."""
    base = espn.base_url(league)
    this_year = datetime.now(timezone.utc).year
    for y in [this_year, this_year - 1]:
        data = espn.get(f"{base}/seasons/{y}/athletes", {"limit": 1})
        if data and data.get("count", 0) > 0:
            return y
    return this_year - 1


def _fetch_athlete_ids_for_season(league: str, season_year: int) -> set:
    base = espn.base_url(league)
    items = espn.get_all_paginated(f"{base}/seasons/{season_year}/athletes", {"limit": 1000})
    ids = set()
    for item in items:
        ref = item.get("$ref", "")
        aid = espn.extract_id_from_ref(ref)
        if aid:
            ids.add(aid)
    return ids


def _fetch_roster_ids(league: str, season_year: int) -> set:
    base = espn.base_url(league)
    teams_data = espn.get(f"{base}/seasons/{season_year}/teams", {"limit": 100})
    if not teams_data:
        return set()
    team_ids = []
    for item in teams_data.get("items", []):
        ref = item.get("$ref", "")
        tid = espn.extract_id_from_ref(ref)
        if tid:
            team_ids.append(tid)

    ids = set()
    def fetch_team_roster(tid):
        result = set()
        items = espn.get_all_paginated(f"{base}/seasons/{season_year}/teams/{tid}/athletes", {"limit": 200})
        for item in items:
            ref = item.get("$ref", "")
            aid = espn.extract_id_from_ref(ref)
            if aid:
                result.add(aid)
        return result

    roster_sets = espn.map_concurrent(fetch_team_roster, team_ids, desc="rosters")
    for s in roster_sets:
        if s:
            ids.update(s)
    return ids


def _fetch_athlete_detail(league: str, aid: str) -> dict:
    base = espn.base_url(league)
    data = espn.get(f"{base}/athletes/{aid}")
    if not data:
        return {}
    result = {
        "name": data.get("fullName") or data.get("displayName", ""),
        "dob": _parse_dob(data.get("dateOfBirth")),
        "heightIn": _inches_to_int(data.get("height")),
        "pos": (data.get("position") or {}).get("abbreviation"),
    }
    return result


def _fetch_seasons_played(league: str, aid: str) -> list[int]:
    base = espn.base_url(league)
    data = espn.get(f"{base}/athletes/{aid}/seasons", {"limit": 100})
    if not data:
        return []
    years = []
    for item in data.get("items", []):
        ref = item.get("$ref", "")
        match = __import__("re").search(r"/seasons/(\d{4})", ref)
        if match:
            years.append(int(match.group(1)))
    return sorted(years)


def _fetch_season_stats(league: str, aid: str, year: int) -> Optional[dict]:
    """Return mapped stat dict for one season, or None if 404/no stats."""
    base = espn.base_url(league)
    stype = "2" if league == "wnba" else "1"
    data = espn.get(f"{base}/seasons/{year}/types/{stype}/athletes/{aid}/statistics")
    if not data:
        return None
    # Flatten splits.categories[].stats[]
    flat = {}
    for cat in (data.get("splits") or {}).get("categories") or []:
        for stat in cat.get("stats") or []:
            name = stat.get("name")
            val = stat.get("value")
            if name and val is not None:
                flat[name] = val

    name_map = _stat_names_for_league(league)
    result = {}
    for key, espn_name in name_map.items():
        if espn_name in flat:
            result[key] = flat[espn_name]
    return result if result else None


def _fetch_last_team(league: str, aid: str, teams_cache: dict) -> Optional[dict]:
    base = espn.base_url(league)
    data = espn.get(f"{base}/athletes/{aid}/statisticslog")
    if not data:
        return None
    best_season = -1
    best_team_id = None
    best_team_year = None
    import re
    for entry in data.get("entries") or []:
        season_ref = (entry.get("season") or {}).get("$ref", "")
        sm = re.search(r"/seasons/(\d{4})", season_ref)
        if not sm:
            continue
        s_year = int(sm.group(1))
        for stat_item in entry.get("statistics") or []:
            if stat_item.get("type") == "team":
                team_ref = (stat_item.get("team") or {}).get("$ref", "")
                tid = espn.extract_id_from_ref(team_ref)
                if tid and s_year > best_season:
                    best_season = s_year
                    best_team_id = tid
                    best_team_year = s_year
    if not best_team_id or not best_team_year:
        return None
    return _resolve_team(league, best_team_id, best_team_year, teams_cache)


def _resolve_team(league: str, team_id: str, season_year: int, teams_cache: dict) -> Optional[dict]:
    cache_key = f"{league}:{season_year}:{team_id}"
    if cache_key in teams_cache:
        return teams_cache[cache_key]
    base = espn.base_url(league)
    data = espn.get(f"{base}/seasons/{season_year}/teams/{team_id}")
    if not data:
        # Try current year
        import datetime as dt
        cur_year = dt.datetime.now(timezone.utc).year
        data = espn.get(f"{base}/seasons/{cur_year}/teams/{team_id}")
    if not data:
        return None
    team = {
        "id": team_id,
        "seasonYear": season_year,
        "abbr": data.get("abbreviation"),
        "name": data.get("displayName") or data.get("name"),
        "color": data.get("color"),
    }
    teams_cache[cache_key] = team
    return team


# ---------------------------------------------------------------------------
# Full player fetch
# ---------------------------------------------------------------------------

def _build_player_record(league: str, aid: str, current_season: int, teams_cache: dict) -> Optional[dict]:
    """Fetch all data for one player and return a record, or None if not usable."""
    detail = _fetch_athlete_detail(league, aid)
    if not detail.get("name"):
        return None

    years = _fetch_seasons_played(league, aid)
    if not years:
        return None

    # Fetch stats for every season
    seasons = {}
    for year in years:
        stats = _fetch_season_stats(league, aid, year)
        if stats and _has_games(stats, league):
            seasons[str(year)] = stats

    if not seasons:
        return None  # player with no games is skipped

    last_team = _fetch_last_team(league, aid, teams_cache)

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "league": league,
        "id": aid,
        "name": detail["name"],
        "dob": detail.get("dob"),
        "heightIn": detail.get("heightIn"),
        "pos": detail.get("pos"),
        "seasons": seasons,
        "lastTeam": last_team,
        "fetchedAt": now_utc,
    }


# ---------------------------------------------------------------------------
# Incremental update
# ---------------------------------------------------------------------------

def _should_refresh_existing(record: dict, current_season: int) -> bool:
    """True if we should refetch recent seasons for an existing player."""
    seasons_with_data = [int(y) for y in record.get("seasons", {})]
    if not seasons_with_data:
        return True
    last = max(seasons_with_data)
    return last >= current_season - 1


def _refresh_existing(record: dict, league: str, current_season: int, teams_cache: dict) -> dict:
    """Refresh last 2 seasons, last team, and detail if dob/height missing."""
    aid = record["id"]
    for year in [current_season - 1, current_season]:
        stats = _fetch_season_stats(league, aid, year)
        if stats and _has_games(stats, league):
            record["seasons"][str(year)] = stats
        elif str(year) in record.get("seasons", {}):
            pass  # keep existing
    record["lastTeam"] = _fetch_last_team(league, aid, teams_cache) or record.get("lastTeam")
    if not record.get("dob") or record.get("heightIn") is None:
        detail = _fetch_athlete_detail(league, aid)
        if detail.get("dob"):
            record["dob"] = detail["dob"]
        if detail.get("heightIn") is not None:
            record["heightIn"] = detail["heightIn"]
    record["fetchedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return record


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def load_dataset() -> dict:
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE) as f:
            return json.load(f)
    return {}


def load_teams_cache() -> dict:
    if os.path.exists(TEAMS_FILE):
        with open(TEAMS_FILE) as f:
            return json.load(f)
    return {}


def _write_atomic(path: str, data: dict):
    dir_ = os.path.dirname(path)
    with tempfile.NamedTemporaryFile("w", dir=dir_, delete=False, suffix=".tmp") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        tmp = f.name
    os.replace(tmp, path)


def _was_recently_fetched(dataset: dict) -> bool:
    fetched_times = [
        datetime.fromisoformat(r["fetchedAt"].replace("Z", "+00:00"))
        for r in dataset.values() if r.get("fetchedAt")
    ]
    if not fetched_times:
        return False
    most_recent = max(fetched_times)
    age_hours = (datetime.now(timezone.utc) - most_recent).total_seconds() / 3600
    return age_hours < REFRESH_SKIP_HOURS


def build(force: bool = False):
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    dataset = load_dataset()
    teams_cache = load_teams_cache()

    logger.info("Discovering WNBA players…")
    wnba_season = _fetch_league_current_season("wnba")
    wnba_ids = _fetch_athlete_ids_for_season("wnba", wnba_season)
    wnba_ids |= _fetch_roster_ids("wnba", wnba_season)
    logger.info(f"  WNBA: {len(wnba_ids)} unique IDs (season {wnba_season})")

    logger.info("Discovering NWSL players…")
    nwsl_season = _fetch_league_current_season("nwsl")
    nwsl_ids: set = set()
    for year in range(config.NWSL_DATA_START, nwsl_season + 1):
        year_ids = _fetch_athlete_ids_for_season("nwsl", year)
        nwsl_ids |= year_ids
    nwsl_ids |= _fetch_roster_ids("nwsl", nwsl_season)
    logger.info(f"  NWSL: {len(nwsl_ids)} unique IDs ({config.NWSL_DATA_START}–{nwsl_season})")

    all_new: list[tuple[str, str]] = []
    to_refresh: list[str] = []

    skip_refresh = not force and _was_recently_fetched(dataset)

    for aid in wnba_ids:
        key = f"wnba:{aid}"
        if key not in dataset:
            all_new.append(("wnba", aid))
        elif not skip_refresh and _should_refresh_existing(dataset[key], wnba_season):
            to_refresh.append(key)

    for aid in nwsl_ids:
        key = f"nwsl:{aid}"
        if key not in dataset:
            all_new.append(("nwsl", aid))
        elif not skip_refresh and _should_refresh_existing(dataset[key], nwsl_season):
            to_refresh.append(key)

    logger.info(f"New players to fetch: {len(all_new)}, existing to refresh: {len(to_refresh)}")

    # Fetch new players in parallel, write atomically every 100
    def fetch_new(args):
        league, aid = args
        try:
            cs = wnba_season if league == "wnba" else nwsl_season
            return f"{league}:{aid}", _build_player_record(league, aid, cs, teams_cache)
        except Exception as e:
            logger.error(f"Failed new player {league}:{aid}: {e}")
            return f"{league}:{aid}", None

    batch = []
    for i, item in enumerate(all_new):
        batch.append(item)
        if len(batch) >= 10:
            results = espn.map_concurrent(fetch_new, batch, desc="new players")
            for key, rec in results:
                if rec:
                    dataset[key] = rec
            batch = []
            if (i + 1) % 100 == 0:
                _write_atomic(DATA_FILE, dataset)
                _write_atomic(TEAMS_FILE, teams_cache)
                logger.info(f"  Wrote checkpoint ({i+1}/{len(all_new)} new players done)")
    if batch:
        results = espn.map_concurrent(fetch_new, batch, desc="new players final")
        for key, rec in results:
            if rec:
                dataset[key] = rec
    _write_atomic(DATA_FILE, dataset)

    # Refresh existing
    if to_refresh:
        logger.info(f"Refreshing {len(to_refresh)} existing players…")
        def refresh_one(key):
            rec = dataset.get(key, {})
            league = rec.get("league", "wnba")
            cs = wnba_season if league == "wnba" else nwsl_season
            return key, _refresh_existing(dict(rec), league, cs, teams_cache)

        refresh_results = espn.map_concurrent(refresh_one, to_refresh, desc="refresh")
        for key, rec in refresh_results:
            if key and rec:
                dataset[key] = rec
        _write_atomic(DATA_FILE, dataset)
        _write_atomic(TEAMS_FILE, teams_cache)

    # Validate counts
    wnba_count = sum(1 for k in dataset if k.startswith("wnba:"))
    nwsl_count = sum(1 for k in dataset if k.startswith("nwsl:"))
    logger.info(f"Dataset: {wnba_count} WNBA, {nwsl_count} NWSL players")
    if wnba_count < 150:
        logger.error(f"WNBA player count {wnba_count} < 150 — dataset incomplete")
        sys.exit(1)
    if nwsl_count < 500:
        logger.error(f"NWSL player count {nwsl_count} < 500 — dataset incomplete")
        sys.exit(1)
    logger.info("Dataset build complete.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="Force refetch all players")
    args = parser.parse_args()
    build(force=args.force)
