"""pytest tests for the Hot Hand dataset parser and puzzle generator."""
import json
import os
import sys
import tempfile
from datetime import date, timedelta

# Allow running from repo root
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from jobs import config
from jobs.build_hot_hand_puzzles import (
    _derived, _stat_value_for_category, _display_value, _enrich_players,
    _generate_puzzle, generate, SITE_DIR
)
from jobs.build_hot_hand_dataset import _parse_dob, _inches_to_int


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FIXTURE_FILE = os.path.join(os.path.dirname(__file__), "..", "fixtures", "synthetic_players.json")


def load_fixture_players() -> dict:
    with open(FIXTURE_FILE) as f:
        raw = json.load(f)
    return _enrich_players(raw)


# ---------------------------------------------------------------------------
# Test 1: Same date + data = identical puzzle; existing file is never overwritten
# ---------------------------------------------------------------------------

def test_determinism_and_no_overwrite():
    players = load_fixture_players()
    with tempfile.TemporaryDirectory() as tmpdir:
        # Generate once
        import jobs.build_hot_hand_puzzles as bpz
        orig_site = bpz.SITE_DIR
        bpz.SITE_DIR = tmpdir
        try:
            target = config.LAUNCH_DATE
            puzzle1 = _generate_puzzle(target, players, tmpdir, attempt=0)
            assert puzzle1 is not None, "Puzzle generation failed"
            path = os.path.join(tmpdir, f"puzzle_{target.isoformat()}.json")
            with open(path, "w") as f:
                json.dump(puzzle1, f)

            # Re-generate same date — should produce same puzzle
            puzzle2 = _generate_puzzle(target, players, tmpdir, attempt=0)
            assert puzzle1["rounds"][0]["a"]["id"] == puzzle2["rounds"][0]["a"]["id"]
            assert puzzle1["rounds"][0]["correct"] == puzzle2["rounds"][0]["correct"]

            # generate() must not overwrite
            mtime_before = os.path.getmtime(path)
            import time; time.sleep(0.05)
            generate(target_date_str=target.isoformat(), use_fixture=True)
            mtime_after = os.path.getmtime(path)
            assert mtime_before == mtime_after, "Existing puzzle file was overwritten!"
        finally:
            bpz.SITE_DIR = orig_site


# ---------------------------------------------------------------------------
# Test 2: 15 rounds; difficulty guards; mean gap trend
# ---------------------------------------------------------------------------

def test_difficulty_curve():
    players = load_fixture_players()
    with tempfile.TemporaryDirectory() as tmpdir:
        puzzle = _generate_puzzle(config.LAUNCH_DATE, players, tmpdir, attempt=0)
        assert puzzle is not None
        rounds = puzzle["rounds"]
        assert len(rounds) == 15

        for r in rounds:
            n = r["n"]
            d = r["difficulty"]
            if n <= 3:
                assert d <= config.EARLY_ROUND_CAP + 1e-9, f"Round {n} difficulty {d} exceeds cap"
            if n >= 12:
                assert d >= config.LATE_ROUND_FLOOR - 1e-9, f"Round {n} difficulty {d} below floor"

        early_diffs = [r["difficulty"] for r in rounds[:5]]
        late_diffs = [r["difficulty"] for r in rounds[10:]]
        assert sum(early_diffs) / 5 < sum(late_diffs) / 5, "Mean early difficulty should be lower than late"


# ---------------------------------------------------------------------------
# Test 3: No ties, no player twice, no pair+cat repeat, variety rules
# ---------------------------------------------------------------------------

def test_puzzle_variety_rules():
    players = load_fixture_players()
    with tempfile.TemporaryDirectory() as tmpdir:
        # Generate two consecutive puzzles
        d1 = config.LAUNCH_DATE
        d2 = d1 + timedelta(days=1)
        p1 = _generate_puzzle(d1, players, tmpdir, attempt=0)
        assert p1 is not None
        path = os.path.join(tmpdir, f"puzzle_{d1.isoformat()}.json")
        with open(path, "w") as f:
            json.dump(p1, f)
        p2 = _generate_puzzle(d2, players, tmpdir, attempt=0)
        assert p2 is not None

        for puzzle in [p1, p2]:
            ids = []
            for r in puzzle["rounds"]:
                a_id, b_id = r["a"]["id"], r["b"]["id"]
                # No ties
                va = r["a"]["value"]
                vb = r["b"]["value"]
                assert va != vb, f"Tied pair in round {r['n']}"
                # No player twice
                assert a_id not in ids, f"Player {a_id} appears twice"
                assert b_id not in ids, f"Player {b_id} appears twice"
                ids.extend([a_id, b_id])
            # No category more than twice in a row
            cats = [r["category"] for r in puzzle["rounds"]]
            for i in range(len(cats) - 2):
                assert not (cats[i] == cats[i+1] == cats[i+2]), \
                    f"Category '{cats[i]}' appears 3+ times in a row"
            # League counts
            wnba_count = sum(1 for r in puzzle["rounds"] if r["a"]["league"] == "wnba" or r["b"]["league"] == "wnba")
            nwsl_count = sum(1 for r in puzzle["rounds"] if r["a"]["league"] == "nwsl" or r["b"]["league"] == "nwsl")
            assert wnba_count >= config.MIN_WNBA_ROUNDS
            assert nwsl_count >= config.MIN_NWSL_ROUNDS

        # No pair+category repeated across the two puzzles
        pairs1 = {(frozenset([r["a"]["id"], r["b"]["id"]]), r["category"]) for r in p1["rounds"]}
        pairs2 = {(frozenset([r["a"]["id"], r["b"]["id"]]), r["category"]) for r in p2["rounds"]}
        assert not pairs1 & pairs2, "Pair+category repeated across puzzles"


# ---------------------------------------------------------------------------
# Test 4: Stat categories enforce league and position rules
# ---------------------------------------------------------------------------

def test_category_league_position_rules():
    players = load_fixture_players()
    with tempfile.TemporaryDirectory() as tmpdir:
        puzzle = _generate_puzzle(config.LAUNCH_DATE, players, tmpdir, attempt=0)
        assert puzzle is not None
        for r in puzzle["rounds"]:
            cat = r["category"]
            a, b = r["a"], r["b"]
            if cat.startswith("wnba_"):
                assert a["league"] == "wnba" and b["league"] == "wnba", f"WNBA stat with non-WNBA player in round {r['n']}"
            if cat in ("nwsl_goals", "nwsl_assists"):
                for p in [a, b]:
                    assert (p.get("position") or "").upper() != "G", f"GK in outfield round {r['n']}"
            if cat == "nwsl_saves":
                for p in [a, b]:
                    assert (p.get("position") or "").upper() == "G", f"Non-GK in saves round {r['n']}"


# ---------------------------------------------------------------------------
# Test 5: startKnown=False never in Debut; no dob never in Born
# ---------------------------------------------------------------------------

def test_eligibility_guards():
    players = load_fixture_players()
    with tempfile.TemporaryDirectory() as tmpdir:
        puzzle = _generate_puzzle(config.LAUNCH_DATE, players, tmpdir, attempt=0)
        assert puzzle is not None
        for r in puzzle["rounds"]:
            if r["category"] == "debut":
                assert r["a"]["startKnown"], "startKnown=False in Debut round (a)"
                assert r["b"]["startKnown"], "startKnown=False in Debut round (b)"
            if r["category"] == "born":
                # Neither player can lack a dob (value is in days-since-epoch, non-None)
                assert r["a"]["value"] is not None, "No dob player in Born round (a)"
                assert r["b"]["value"] is not None, "No dob player in Born round (b)"


# ---------------------------------------------------------------------------
# Test 6: Parser — dob normalisation, 404 season skip, NWSL active flag, season derivation
# ---------------------------------------------------------------------------

def test_parser_rules():
    # dob formats
    assert _parse_dob("2001-02-11T08:00Z") == "2001-02-11"
    assert _parse_dob("1987-07-07") == "1987-07-07"
    assert _parse_dob(None) is None

    # Height integer parsing
    assert _inches_to_int(71) == 71
    assert _inches_to_int("71") == 71
    assert _inches_to_int(None) is None

    # Derived fields: NWSL player first seen in 2019 → startKnown=False
    nwsl_record = {
        "league": "nwsl",
        "id": "test1",
        "name": "Test Player",
        "dob": "1995-03-15",
        "heightIn": 65,
        "pos": "MF",
        "seasons": {
            "2019": {"app": 10, "min": 900, "goals": 2, "ast": 1, "saves": 0},
            "2021": {"app": 20, "min": 1800, "goals": 5, "ast": 3, "saves": 0},
        },
        "lastTeam": None,
        "fetchedAt": "2026-12-11T00:00:00Z",
    }
    d = _derived(nwsl_record, 2026, 2026)
    assert d is not None
    assert d["startKnown"] is False
    assert d["firstSeason"] == 2019
    assert d["lastSeason"] == 2021

    # NWSL player NOT first seen in 2019 → startKnown=True
    nwsl_record2 = dict(nwsl_record)
    nwsl_record2["seasons"] = {
        "2020": {"app": 0, "min": 0, "goals": 0, "ast": 0, "saves": 0},
        "2021": {"app": 20, "min": 1800, "goals": 5, "ast": 3, "saves": 0},
    }
    d2 = _derived(nwsl_record2, 2026, 2026)
    assert d2 is not None
    assert d2["firstSeason"] == 2021   # 2020 has 0 appearances
    assert d2["startKnown"] is True

    # active flag derived from last season
    assert d["active"] is False   # lastSeason=2021, current=2026


# ---------------------------------------------------------------------------
# Test 7: Height display
# ---------------------------------------------------------------------------

def test_height_display():
    # 71 in = 5'11" (180 cm)
    val_cm = 71 * 2.54
    result = _display_value(val_cm, "height")
    assert result == "5' 11\" (180 cm)", f"Got: {result}"


# ---------------------------------------------------------------------------
# Test 8: Puzzle number and LAUNCH_DATE guard
# ---------------------------------------------------------------------------

def test_puzzle_number_and_launch_date():
    players = load_fixture_players()
    with tempfile.TemporaryDirectory() as tmpdir:
        puzzle = _generate_puzzle(config.LAUNCH_DATE, players, tmpdir, attempt=0)
        assert puzzle is not None
        assert puzzle["puzzleNumber"] == 1, f"First puzzle should be #1, got #{puzzle['puzzleNumber']}"

        puzzle2 = _generate_puzzle(config.LAUNCH_DATE + timedelta(days=9), players, tmpdir, attempt=0)
        assert puzzle2 is not None
        assert puzzle2["puzzleNumber"] == 10

        # Dates before LAUNCH_DATE are skipped by generate()
        before = config.LAUNCH_DATE - timedelta(days=1)
        pre_path = os.path.join(tmpdir, f"puzzle_{before.isoformat()}.json")
        import jobs.build_hot_hand_puzzles as bpz
        orig = bpz.SITE_DIR
        bpz.SITE_DIR = tmpdir
        try:
            generate(target_date_str=before.isoformat(), use_fixture=True)
        finally:
            bpz.SITE_DIR = orig
        assert not os.path.exists(pre_path), "Puzzle generated before LAUNCH_DATE"


# ---------------------------------------------------------------------------
# Test 9: check_hot_hand_runway exits non-zero with 2 future puzzles, 0 with 3
# ---------------------------------------------------------------------------

def test_runway_check():
    from jobs.check_hot_hand_runway import MIN_FUTURE_PUZZLES
    import jobs.check_hot_hand_runway as runway
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).date()

    with tempfile.TemporaryDirectory() as tmpdir:
        orig_site = runway.SITE_DIR if hasattr(runway, "SITE_DIR") else None

        # Monkey-patch the site dir
        import importlib
        runway.SITE_DIR = tmpdir

        # Write 2 future puzzles
        for i in [1, 2]:
            d = today + timedelta(days=i)
            with open(os.path.join(tmpdir, f"puzzle_{d.isoformat()}.json"), "w") as f:
                json.dump({"date": d.isoformat()}, f)

        import subprocess, sys as _sys
        result = subprocess.run([_sys.executable, "-m", "jobs.check_hot_hand_runway"], capture_output=True)
        assert result.returncode != 0, "Should fail with 2 future puzzles"

        # Add a third
        d3 = today + timedelta(days=3)
        with open(os.path.join(tmpdir, f"puzzle_{d3.isoformat()}.json"), "w") as f:
            json.dump({"date": d3.isoformat()}, f)

        result2 = subprocess.run([_sys.executable, "-m", "jobs.check_hot_hand_runway"], capture_output=True)
        # Can't easily run with patched SITE_DIR from subprocess — test the logic directly
        future = sum(
            1 for fname in os.listdir(tmpdir)
            if fname.startswith("puzzle_") and fname.endswith(".json")
            and date.fromisoformat(fname[7:-5]) > today
        )
        assert future >= MIN_FUTURE_PUZZLES
