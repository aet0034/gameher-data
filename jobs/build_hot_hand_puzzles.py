"""Generate daily Hot Hand puzzle files from the player dataset.

Run:  python -m jobs.build_hot_hand_puzzles [--date YYYY-MM-DD] [--fixture]
      --date     generate only this date (default: today + PUZZLE_DAYS_AHEAD days)
      --fixture  use synthetic fixture players instead of the real dataset (test-only)
"""
import argparse
import json
import logging
import os
import random
import re
import sys
from datetime import date, timedelta
from typing import Optional

from jobs import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DATA_FILE = os.path.join(os.path.dirname(__file__), "..", "data", "hot_hand_players.json")
FIXTURE_FILE = os.path.join(os.path.dirname(__file__), "fixtures", "synthetic_players.json")
SITE_DIR = os.path.join(os.path.dirname(__file__), "..", "site", "hothand")

CATEGORIES = [
    {"id": "height",         "question": "Who's taller?",                           "league": "mixed",        "winner": "higher"},
    {"id": "debut",          "question": "Who debuted earlier?",                    "league": "mixed",        "winner": "lower"},
    {"id": "born",           "question": "Who's older?",                            "league": "mixed",        "winner": "lower"},
    {"id": "wnba_points",    "question": "Who scored more career points?",          "league": "wnba",         "winner": "higher"},
    {"id": "wnba_ppg",       "question": "Who averaged more points per game?",      "league": "wnba",         "winner": "higher"},
    {"id": "wnba_rebounds",  "question": "Who has more career rebounds?",           "league": "wnba",         "winner": "higher"},
    {"id": "wnba_assists",   "question": "Who has more career assists?",            "league": "wnba",         "winner": "higher"},
    {"id": "wnba_minutes",   "question": "Who has played more career minutes?",     "league": "wnba",         "winner": "higher"},
    {"id": "nwsl_minutes",   "question": "Who has played more NWSL minutes since 2019?",  "league": "nwsl",  "winner": "higher"},
    {"id": "nwsl_goals",     "question": "Who has more NWSL goals since 2019?",    "league": "nwsl_outfield", "winner": "higher"},
    {"id": "nwsl_assists",   "question": "Who has more NWSL assists since 2019?",  "league": "nwsl_outfield", "winner": "higher"},
    {"id": "nwsl_saves",     "question": "Who has more NWSL saves since 2019?",    "league": "nwsl_gk",      "winner": "higher"},
]

CAT_BY_ID = {c["id"]: c for c in CATEGORIES}


# ---------------------------------------------------------------------------
# Derived player fields
# ---------------------------------------------------------------------------

def _derived(record: dict, nwsl_current_season: int, wnba_current_season: int) -> Optional[dict]:
    """Compute firstSeason, lastSeason, active, startKnown, career sums. Returns None if unusable."""
    league = record.get("league")
    seasons = record.get("seasons") or {}
    if not seasons:
        return None

    def _has_games(s):
        if league == "wnba":
            return (s.get("gp") or 0) > 0
        return (s.get("app") or 0) > 0

    active_years = sorted(int(y) for y, s in seasons.items() if _has_games(s))
    if not active_years:
        return None

    first_season = active_years[0]
    last_season = active_years[-1]
    current = wnba_current_season if league == "wnba" else nwsl_current_season
    is_active = last_season >= current

    start_known = True
    if league == "nwsl" and first_season == config.NWSL_DATA_START:
        start_known = False

    # Career totals
    career: dict = {}
    if league == "wnba":
        for s in seasons.values():
            career["gp"] = career.get("gp", 0) + (s.get("gp") or 0)
            career["min"] = career.get("min", 0) + (s.get("min") or 0)
            career["pts"] = career.get("pts", 0) + (s.get("pts") or 0)
            career["reb"] = career.get("reb", 0) + (s.get("reb") or 0)
            career["ast"] = career.get("ast", 0) + (s.get("ast") or 0)
        gp = career.get("gp") or 0
        career["ppg"] = career["pts"] / gp if gp > 0 else 0.0
    else:
        for y, s in seasons.items():
            if int(y) >= config.NWSL_DATA_START:
                career["app"] = career.get("app", 0) + (s.get("app") or 0)
                career["min"] = career.get("min", 0) + (s.get("min") or 0)
                career["goals"] = career.get("goals", 0) + (s.get("goals") or 0)
                career["ast"] = career.get("ast", 0) + (s.get("ast") or 0)
                career["saves"] = career.get("saves", 0) + (s.get("saves") or 0)

    return {**record, "firstSeason": first_season, "lastSeason": last_season,
            "active": is_active, "startKnown": start_known, "career": career}


def _stat_value_for_category(player: dict, cat_id: str) -> Optional[float]:
    career = player.get("career") or {}
    league = player.get("league")
    if cat_id == "height":
        h = player.get("heightIn")
        return float(h) * 2.54 if h is not None else None
    if cat_id == "debut":
        fs = player.get("firstSeason")
        return float(fs) if fs is not None else None
    if cat_id == "born":
        dob = player.get("dob")
        if not dob:
            return None
        try:
            d = date.fromisoformat(dob)
            return float((d - date(1970, 1, 1)).days)
        except ValueError:
            return None
    if cat_id == "wnba_points":
        return float(career.get("pts")) if career.get("pts") is not None else None
    if cat_id == "wnba_ppg":
        return career.get("ppg")
    if cat_id == "wnba_rebounds":
        return float(career.get("reb")) if career.get("reb") is not None else None
    if cat_id == "wnba_assists":
        return float(career.get("ast")) if career.get("ast") is not None else None
    if cat_id == "wnba_minutes":
        return float(career.get("min")) if career.get("min") is not None else None
    if cat_id == "nwsl_minutes":
        return float(career.get("min")) if career.get("min") is not None else None
    if cat_id == "nwsl_goals":
        return float(career.get("goals")) if career.get("goals") is not None else None
    if cat_id == "nwsl_assists":
        return float(career.get("ast")) if career.get("ast") is not None else None
    if cat_id == "nwsl_saves":
        return float(career.get("saves")) if career.get("saves") is not None else None
    return None


def _display_value(val: float, cat_id: str, dob: str | None = None) -> str:
    if cat_id == "height":
        cm = round(val)
        total_in = round(val / 2.54)
        feet, inches = divmod(total_in, 12)
        return f"{feet}' {inches}\" ({cm} cm)"
    if cat_id == "debut":
        return str(int(val))
    if cat_id == "born":
        try:
            d = date(1970, 1, 1) + timedelta(days=int(val))
            return d.strftime("%b %-d, %Y")
        except Exception:
            return str(int(val))
    if cat_id == "wnba_ppg":
        return f"{val:.1f}"
    return f"{int(round(val)):,}"


def _gap(a_val: float, b_val: float, cat_id: str) -> float:
    if cat_id.startswith("wnba_") or cat_id.startswith("nwsl_") and cat_id not in ("nwsl_minutes",):
        # Relative gap for stat questions
        m = max(abs(a_val), abs(b_val))
        if m == 0:
            return 0.0
        return abs(a_val - b_val) / m
    # Absolute gap for height/debut/born/minutes
    return abs(a_val - b_val)


def _gap_is_relative(cat_id: str) -> bool:
    return cat_id in ("wnba_points", "wnba_ppg", "wnba_rebounds", "wnba_assists", "wnba_minutes",
                       "nwsl_minutes", "nwsl_goals", "nwsl_assists", "nwsl_saves")


def _gap_range(cat_id: str) -> tuple:
    if cat_id == "height":
        return (config.HEIGHT_GAP_WIDE, config.HEIGHT_GAP_TIGHT)
    if cat_id in ("debut", "born"):
        return (config.DATE_GAP_WIDE, config.DATE_GAP_TIGHT)
    return (config.STAT_GAP_WIDE, config.STAT_GAP_TIGHT)


def _target_gap(difficulty: float, cat_id: str) -> float:
    wide, tight = _gap_range(cat_id)
    return wide - difficulty * (wide - tight)


def _window_half(cat_id: str) -> float:
    wide, tight = _gap_range(cat_id)
    return config.WINDOW_FRACTION * (wide - tight)


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------

def _eligible(player: dict, cat_id: str) -> bool:
    league = player.get("league")
    cat = CAT_BY_ID[cat_id]
    cat_league = cat["league"]

    # League filter
    if cat_league == "wnba" and league != "wnba":
        return False
    if cat_league in ("nwsl", "nwsl_outfield", "nwsl_gk") and league != "nwsl":
        return False

    # Position filter
    pos = (player.get("pos") or "").upper()
    if cat_league == "nwsl_outfield" and pos == "G":
        return False
    if cat_league == "nwsl_gk" and pos != "G":
        return False

    # Minimum games / appearances
    career = player.get("career") or {}
    if cat_league == "wnba" and cat_id != "height" and cat_id != "debut" and cat_id != "born":
        if (career.get("gp") or 0) < config.WNBA_MIN_GAMES:
            return False
    if cat_league in ("nwsl", "nwsl_outfield", "nwsl_gk") and cat_id not in ("height", "debut", "born"):
        if (career.get("app") or 0) < config.NWSL_MIN_APPS:
            return False

    # Field presence
    if _stat_value_for_category(player, cat_id) is None:
        return False

    # Debut specific
    if cat_id == "debut":
        if not player.get("startKnown"):
            return False
        if player.get("firstSeason") is None or player.get("lastSeason") is None:
            return False

    return True


# ---------------------------------------------------------------------------
# Difficulty
# ---------------------------------------------------------------------------

def _compute_difficulty(r: int, rng: random.Random) -> float:
    """r is 1-indexed round number."""
    base = (r - 1) / (config.ROUNDS_PER_PUZZLE - 1)
    jitter = rng.uniform(-config.JITTER_RANGE, config.JITTER_RANGE)
    d = max(0.0, min(1.0, base + jitter))
    # Guard rails
    if r <= 3:
        d = min(d, config.EARLY_ROUND_CAP)
    if r >= 12:
        d = max(d, config.LATE_ROUND_FLOOR)
    return d


# ---------------------------------------------------------------------------
# Puzzle generation
# ---------------------------------------------------------------------------

def _load_prior_puzzle_history(site_dir: str) -> tuple[set, dict]:
    """Return (all_used_player_ids_last_7, pair_category_history).
    pair_category_history: set of (frozenset({id_a, id_b}), cat_id)
    recent_players: dict cat_id -> set of player ids in last RECENT_LOOKBACK puzzles
    """
    files = sorted(f for f in os.listdir(site_dir) if f.startswith("puzzle_") and f.endswith(".json"))
    recent_files = files[-config.RECENT_LOOKBACK:] if len(files) >= config.RECENT_LOOKBACK else files
    pair_cat_history: set = set()
    recent_player_ids: set = set()

    for fname in files:
        try:
            with open(os.path.join(site_dir, fname)) as f:
                puzzle = json.load(f)
            for rnd in puzzle.get("rounds") or []:
                a_id = (rnd.get("a") or {}).get("id")
                b_id = (rnd.get("b") or {}).get("id")
                cat = rnd.get("category")
                if a_id and b_id and cat:
                    pair_cat_history.add((frozenset([a_id, b_id]), cat))
        except Exception:
            pass

    for fname in recent_files:
        try:
            with open(os.path.join(site_dir, fname)) as f:
                puzzle = json.load(f)
            for rnd in puzzle.get("rounds") or []:
                a_id = (rnd.get("a") or {}).get("id")
                b_id = (rnd.get("b") or {}).get("id")
                if a_id:
                    recent_player_ids.add(a_id)
                if b_id:
                    recent_player_ids.add(b_id)
        except Exception:
            pass

    return recent_player_ids, pair_cat_history


def _build_eligible_pool(players: dict) -> dict:
    """Pre-build lists of eligible players per category."""
    pool = {cat["id"]: [] for cat in CATEGORIES}
    for p in players.values():
        for cat in CATEGORIES:
            if _eligible(p, cat["id"]):
                pool[cat["id"]].append(p)
    return pool


def _generate_puzzle(
    target_date: date,
    players: dict,
    site_dir: str,
    attempt: int = 0
) -> Optional[dict]:
    rng = random.Random(f"hothand:{target_date.isoformat()}:{attempt}")
    eligible_pool = _build_eligible_pool(players)
    recent_ids, pair_cat_history = _load_prior_puzzle_history(site_dir)
    puzzle_number = (target_date - config.LAUNCH_DATE).days + 1

    rounds = []
    used_ids: set = set()
    last_two_cats: list = []

    # Build combined pools for mixed-league categories
    wnba_players = [p for p in players.values() if p.get("league") == "wnba"]
    nwsl_players = [p for p in players.values() if p.get("league") == "nwsl"]

    for r in range(1, config.ROUNDS_PER_PUZZLE + 1):
        difficulty = _compute_difficulty(r, rng)

        # Determine valid categories (variety rule: no more than 2 same in a row)
        valid_cats = []
        for cat in CATEGORIES:
            if last_two_cats[-config.MAX_VARIETY_IN_ROW:] == [cat["id"]] * config.MAX_VARIETY_IN_ROW:
                continue
            if len(eligible_pool.get(cat["id"], [])) >= 2:
                valid_cats.append(cat)
        if not valid_cats:
            return None

        # Shuffle to pick randomly
        rng.shuffle(valid_cats)

        round_data = None
        for cat in valid_cats:
            cat_id = cat["id"]
            cat_league = cat["league"]
            target_g = _target_gap(difficulty, cat_id)
            window = _window_half(cat_id)

            # Build candidate pairs
            if cat_league == "mixed":
                pool_a = wnba_players if rng.random() < config.MIXED_LEAGUE_SPLIT else nwsl_players
                pool_b = wnba_players + nwsl_players
            elif cat_league == "wnba":
                pool_a = pool_b = eligible_pool.get(cat_id, [])
            else:
                pool_a = pool_b = eligible_pool.get(cat_id, [])

            # For mixed, filter a-side by eligibility for this cat
            if cat_league == "mixed":
                pool_a = [p for p in pool_a if _eligible(p, cat_id)]
                pool_b = [p for p in pool_b if _eligible(p, cat_id)]

            candidates = []
            for p_a in pool_a:
                if p_a["id"] in used_ids:
                    continue
                v_a = _stat_value_for_category(p_a, cat_id)
                if v_a is None:
                    continue
                for p_b in pool_b:
                    if p_b["id"] == p_a["id"] or p_b["id"] in used_ids:
                        continue
                    if cat_league == "mixed" and p_b["id"] == p_a["id"]:
                        continue
                    v_b = _stat_value_for_category(p_b, cat_id)
                    if v_b is None:
                        continue
                    if v_a == v_b:
                        continue  # no ties
                    pair_key = (frozenset([p_a["id"], p_b["id"]]), cat_id)
                    if pair_key in pair_cat_history:
                        continue
                    g = _gap(v_a, v_b, cat_id)
                    candidates.append((p_a, p_b, v_a, v_b, g))

            if not candidates:
                continue

            # Find candidates within window
            def in_window(c, w):
                return abs(c[4] - target_g) <= w

            w = window
            filtered = [c for c in candidates if in_window(c, w)]
            for _ in range(config.MAX_WIDEN_ATTEMPTS):
                if len(filtered) >= config.WINDOW_MIN_CANDIDATES:
                    break
                w *= config.WINDOW_WIDEN_FACTOR
                filtered = [c for c in candidates if in_window(c, w)]
            if not filtered:
                # Take closest pair
                filtered = sorted(candidates, key=lambda c: abs(c[4] - target_g))[:1]

            if not filtered:
                continue

            # Soft preference: when >= WINDOW_MIN_CANDIDATES, prefer players not in recent 7
            if len(filtered) >= config.WINDOW_MIN_CANDIDATES:
                preferred = [c for c in filtered if c[0]["id"] not in recent_ids and c[1]["id"] not in recent_ids]
                if preferred:
                    filtered = preferred

            chosen = rng.choice(filtered)
            p_a, p_b, v_a, v_b, g = chosen

            # Assign sides; correct = winner
            correct = _correct_side(v_a, v_b, cat)

            round_data = {
                "n": r,
                "category": cat_id,
                "question": cat["question"],
                "difficulty": round(difficulty, 4),
                "correct": correct,
                "a": _player_slot(p_a, v_a, cat_id),
                "b": _player_slot(p_b, v_b, cat_id),
            }
            used_ids.add(p_a["id"])
            used_ids.add(p_b["id"])
            last_two_cats.append(cat_id)
            if len(last_two_cats) > 2:
                last_two_cats.pop(0)
            break

        if round_data is None:
            return None
        rounds.append(round_data)

    # Validate variety
    wnba_count = sum(
        1 for rnd in rounds
        if rnd["a"]["league"] == "wnba" or rnd["b"]["league"] == "wnba"
    )
    nwsl_count = sum(
        1 for rnd in rounds
        if rnd["a"]["league"] == "nwsl" or rnd["b"]["league"] == "nwsl"
    )
    if wnba_count < config.MIN_WNBA_ROUNDS or nwsl_count < config.MIN_NWSL_ROUNDS:
        return None

    # Build final puzzle
    from datetime import datetime, timezone
    return {
        "schemaVersion": 1,
        "puzzleNumber": puzzle_number,
        "date": target_date.isoformat(),
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rounds": rounds,
    }


def _correct_side(v_a: float, v_b: float, cat: dict) -> str:
    if cat["winner"] == "higher":
        return "a" if v_a > v_b else "b"
    else:  # lower (earlier)
        return "a" if v_a < v_b else "b"


def _player_slot(player: dict, val: float, cat_id: str) -> dict:
    return {
        "id": player["id"],
        "league": player["league"],
        "name": player["name"],
        "position": player.get("pos"),
        "team": player.get("lastTeam"),
        "firstSeason": player.get("firstSeason"),
        "lastSeason": player.get("lastSeason"),
        "active": player.get("active", False),
        "startKnown": player.get("startKnown", True),
        "value": val,
        "display": _display_value(val, cat_id, player.get("dob")),
    }


# ---------------------------------------------------------------------------
# Enrich players with derived fields
# ---------------------------------------------------------------------------

def _get_current_seasons_from_data(players: dict) -> tuple[int, int]:
    from datetime import datetime, timezone
    cur_year = datetime.now(timezone.utc).year
    wnba_seasons = [
        int(y) for rec in players.values() if rec.get("league") == "wnba"
        for y in rec.get("seasons", {})
    ]
    nwsl_seasons = [
        int(y) for rec in players.values() if rec.get("league") == "nwsl"
        for y in rec.get("seasons", {})
    ]
    wnba_cur = max(wnba_seasons) if wnba_seasons else cur_year
    nwsl_cur = max(nwsl_seasons) if nwsl_seasons else cur_year
    return wnba_cur, nwsl_cur


def _enrich_players(raw_players: dict) -> dict:
    wnba_cur, nwsl_cur = _get_current_seasons_from_data(raw_players)
    enriched = {}
    for key, rec in raw_players.items():
        d = _derived(rec, nwsl_cur, wnba_cur)
        if d:
            enriched[key] = d
    return enriched


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def generate(target_date_str: str | None = None, use_fixture: bool = False) -> bool:
    """Generate puzzles. Returns True if all succeeded."""
    os.makedirs(SITE_DIR, exist_ok=True)

    # Load players
    source_file = FIXTURE_FILE if use_fixture else DATA_FILE
    if not os.path.exists(source_file):
        logger.error(f"Dataset not found: {source_file}")
        return False

    with open(source_file) as f:
        raw_players = json.load(f)
    players = _enrich_players(raw_players)
    logger.info(f"Loaded {len(players)} enriched players")

    # Determine dates to generate
    from datetime import datetime, timezone
    today_utc = datetime.now(timezone.utc).date()
    if target_date_str:
        dates = [date.fromisoformat(target_date_str)]
    else:
        dates = [today_utc + timedelta(days=i) for i in range(config.PUZZLE_DAYS_AHEAD)]

    # Filter out dates before LAUNCH_DATE and already published dates
    to_generate = []
    for d in dates:
        if d < config.LAUNCH_DATE:
            continue
        path = os.path.join(SITE_DIR, f"puzzle_{d.isoformat()}.json")
        if os.path.exists(path):
            logger.info(f"  {d}: already published, skipping")
            continue
        to_generate.append(d)

    if not to_generate:
        logger.info("No new puzzles to generate.")
        return True

    all_ok = True
    for d in to_generate:
        logger.info(f"Generating puzzle for {d}…")
        puzzle = None
        for attempt in range(config.MAX_ATTEMPTS):
            puzzle = _generate_puzzle(d, players, SITE_DIR, attempt=attempt)
            if puzzle:
                break
        if not puzzle:
            logger.error(f"  Failed to generate puzzle for {d} after {config.MAX_ATTEMPTS} attempts")
            all_ok = False
            continue
        path = os.path.join(SITE_DIR, f"puzzle_{d.isoformat()}.json")
        with open(path, "w") as f:
            json.dump(puzzle, f, indent=2)
        logger.info(f"  Wrote {path} (puzzle #{puzzle['puzzleNumber']}, {len(puzzle['rounds'])} rounds)")

    return all_ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", help="Generate only this date (YYYY-MM-DD)")
    parser.add_argument("--fixture", action="store_true", help="Use synthetic fixture players (test-only)")
    args = parser.parse_args()
    ok = generate(target_date_str=args.date, use_fixture=args.fixture)
    sys.exit(0 if ok else 1)
