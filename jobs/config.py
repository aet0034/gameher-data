from datetime import date

# Launch date: puzzle #1 is this date. Never change after first published puzzle.
LAUNCH_DATE = date(2026, 12, 12)

# How many days ahead to publish puzzles (UTC today through today + N - 1)
PUZZLE_DAYS_AHEAD = 7

# ESPN data coverage
NWSL_DATA_START = 2019
WNBA_MIN_GAMES = 100     # career games to qualify for WNBA stat questions
NWSL_MIN_APPS = 50       # appearances (2019 onward) to qualify for NWSL stat questions

# Game rules
ROUNDS_PER_PUZZLE = 15
JITTER_RANGE = 0.25
EARLY_ROUND_CAP = 0.30     # rounds 1-3: difficulty capped at this
LATE_ROUND_FLOOR = 0.50    # rounds 12-15: difficulty floored at this
MIXED_LEAGUE_SPLIT = 0.5   # P(first player is WNBA) for mixed-league questions
WINDOW_FRACTION = 0.15     # ±15% of full range around the target gap
WINDOW_MIN_CANDIDATES = 20
WINDOW_WIDEN_FACTOR = 1.5  # each widen step multiplies the window by this
MAX_WIDEN_ATTEMPTS = 10
MAX_VARIETY_IN_ROW = 2     # same category appears at most twice in a row
MIN_WNBA_ROUNDS = 4        # at least 4 rounds include a WNBA player
MIN_NWSL_ROUNDS = 4        # at least 4 rounds include an NWSL player
RECENT_LOOKBACK = 7        # soft: avoid players from previous N puzzles when candidates >= WINDOW_MIN_CANDIDATES
MAX_ATTEMPTS = 50          # max generation attempts before skipping a date

# Gap tables: (widest_gap, tightest_gap) for difficulty 0 → 1
HEIGHT_GAP_WIDE = 25.0     # cm
HEIGHT_GAP_TIGHT = 2.54    # cm (1 inch = smallest real gap since ESPN uses whole inches)
DATE_GAP_WIDE = 12         # years
DATE_GAP_TIGHT = 1         # year
STAT_GAP_WIDE = 0.60       # relative gap |a-b|/max(a,b)
STAT_GAP_TIGHT = 0.05

# Network
CONCURRENCY = 4
ESPN_USER_AGENT = "Mozilla/5.0"
ESPN_RETRY_COUNT = 2
ESPN_429_DELAY = 30        # seconds to wait after a 429
ESPN_429_CONCURRENCY = 2   # drop concurrency after a 429
