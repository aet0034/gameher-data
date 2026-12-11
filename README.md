# gameher-data

Daily puzzle data and publishing pipeline for the GameHer Hot Hand feature.

## Structure

```
jobs/
  config.py                  Constants (LAUNCH_DATE, gap tables, game rules)
  espn.py                    ESPN API client (User-Agent, retry, 429, thread pool)
  build_hot_hand_dataset.py  Discovers and refreshes the player dataset
  build_hot_hand_puzzles.py  Generates daily puzzle files from the dataset
  check_hot_hand_runway.py   Gate: fails if fewer than 3 future puzzles exist
  fixtures/                  Synthetic players for generator tests (never published)
  tests/                     pytest test suite
data/
  hot_hand_players.json      Player dataset (committed; makes runs incremental)
  hot_hand_teams.json        Team cache
site/
  hothand/                   Published puzzle files (GitHub Pages)
    puzzle_YYYY-MM-DD.json
.github/workflows/daily.yml  Scheduled daily run + Pages deploy
```

The `site/` directory is published to GitHub Pages, so the app reads:
`https://{username}.github.io/gameher-data/hothand/puzzle_{date}.json`

Power Rankings will later add `site/wnba/` and `jobs/build_power_rankings.py`
without changing anything here.

## Running locally

```bash
pip install -r requirements.txt

# Build the full player dataset (runs about 10 000 ESPN requests, ~12 min)
python -m jobs.build_hot_hand_dataset

# Generate today's and next 6 days' puzzles
python -m jobs.build_hot_hand_puzzles

# Generate a specific date
python -m jobs.build_hot_hand_puzzles --date 2026-12-15

# Use synthetic fixtures instead of real data (fast, test-only)
python -m jobs.build_hot_hand_puzzles --fixture

# Check runway (exits non-zero if fewer than 3 future puzzles)
python -m jobs.check_hot_hand_runway

# Run tests
pytest jobs/tests/ -v
```

## GitHub setup (one-time, done by the agent)

1. `gh auth login`  ← **you do this once if gh is not signed in**
2. Create the repo: `gh repo create gameher-data --public`
3. Enable Pages: `gh api -X POST repos/{user}/gameher-data/pages -f build_type=workflow`
4. First run: `gh workflow run daily.yml` then `gh run watch`
5. Verify: `curl https://{user}.github.io/gameher-data/hothand/puzzle_{date}.json`

## Configuration

All tunable constants are in `jobs/config.py`:

| Constant | Default | Meaning |
|---|---|---|
| `LAUNCH_DATE` | 2026-12-12 | Puzzle #1 date. Never change after publishing. |
| `PUZZLE_DAYS_AHEAD` | 7 | How many days ahead to publish |
| `WNBA_MIN_GAMES` | 100 | Min career games for WNBA stat questions |
| `NWSL_MIN_APPS` | 50 | Min 2019+ appearances for NWSL stat questions |
| `EARLY_ROUND_CAP` | 0.30 | Difficulty cap for rounds 1–3 |
| `LATE_ROUND_FLOOR` | 0.50 | Difficulty floor for rounds 12–15 |

## Failure handling

A failed dataset step (ESPN rate-limited, etc.) does not stop puzzle generation —
puzzles are still generated from the stored dataset. The final gate step fails
the run when fewer than 3 future puzzles exist, triggering a GitHub email alert
while preserving any puzzles already published.
