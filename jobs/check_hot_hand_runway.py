"""Exit non-zero if fewer than 3 future puzzles are published.

Used as the final gate step in the GitHub Actions workflow.
"""
import os
import sys
from datetime import datetime, timezone, timedelta

SITE_DIR = os.path.join(os.path.dirname(__file__), "..", "site", "hothand")
MIN_FUTURE_PUZZLES = 3


def check():
    today = datetime.now(timezone.utc).date()
    if not os.path.exists(SITE_DIR):
        print(f"ERROR: site dir not found: {SITE_DIR}", file=sys.stderr)
        sys.exit(1)

    future_count = 0
    for fname in os.listdir(SITE_DIR):
        if not (fname.startswith("puzzle_") and fname.endswith(".json")):
            continue
        date_str = fname[len("puzzle_"):-len(".json")]
        try:
            from datetime import date
            d = date.fromisoformat(date_str)
            if d > today:
                future_count += 1
        except ValueError:
            pass

    print(f"Future puzzles published: {future_count}")
    if future_count < MIN_FUTURE_PUZZLES:
        print(f"ERROR: Only {future_count} future puzzle(s) exist; need >= {MIN_FUTURE_PUZZLES}", file=sys.stderr)
        sys.exit(1)
    print("Runway check passed.")
    sys.exit(0)


if __name__ == "__main__":
    check()
