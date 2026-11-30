"""
Daily AND weekly rank changes (2026-27 basketball): arrows for the
rankings page and for the weekly Rankings Update graphics.

Runs right after the ratings step. It:
  1. Saves today's statewide rank and class rank for every team into
     <sport>_rank_history_2026.json (keyed by the Missouri date; only the
     last 14 days are kept, so the file stays small).
  2. Finds the most recent EARLIER date in that file and writes each
     team's rank from that day into the ratings JSON as
         prev_rank        (statewide rank last update)
         prev_class_rank  (rank within its class last update)
     plus a top-level "prev_rank_date".

Weekly: on each sport's release-day run, today's ranks are also saved
as that week's snapshot (kept all season). Every run then writes
         prev_week_rank        (statewide rank at the last release)
         prev_week_class_rank  (class rank at the last release)
plus a top-level "prev_week_date". On a release day that's last week's
release, so the graphics show the full week's change.
    Boys:  release-day run = Monday morning   (Sunday-to-Sunday games)
    Girls: release-day run = Tuesday morning  (Monday-to-Monday games)

Re-running the workflow on the same day just overwrites today's entry,
so the arrows always compare against the previous day, not against an
earlier run from the same morning. On the very first run there's nothing
to compare to, so no prev_* fields are written and the page shows no
arrows yet.

Usage:  python build_daily_rank_changes_2026.py --sport boys_basketball
        python build_daily_rank_changes_2026.py --sport girls_basketball
"""
import argparse
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

KEEP_DAYS = 14
SEASON = 2026

# Weekday of the run that makes the weekly snapshot (Monday=0, Tuesday=1).
# The 2:47 AM Monday run holds Sunday's games, so boys = Monday, girls = Tuesday.
RELEASE_WEEKDAY = {
    "boys_basketball": 0,
    "girls_basketball": 1,
}


def class_ranks(teams):
    """Rank within each classification by OVR rating (same as the page)."""
    by_class = {}
    for t in sorted(teams, key=lambda t: t.get("ovr_rank") or 99999):
        by_class.setdefault(t.get("classification"), []).append(t)
    out = {}
    for cls, group in by_class.items():
        if cls is None:
            continue
        ordered = sorted(group, key=lambda t: -(t.get("ovr_rating") or 0))  # stable
        for i, t in enumerate(ordered, 1):
            out[t["school"]] = i
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sport", required=True)
    args = ap.parse_args()

    ratings_path = f"{args.sport}_ratings_{SEASON}.json"
    history_path = f"{args.sport}_rank_history_{SEASON}.json"
    if not os.path.exists(ratings_path):
        print(f"No {ratings_path} yet -- skipping.")
        return

    with open(ratings_path, encoding="utf-8") as f:
        ratings = json.load(f)
    teams = ratings.get("teams", [])

    history = {"dates": {}}
    if os.path.exists(history_path):
        with open(history_path, encoding="utf-8") as f:
            history = json.load(f)
    dates = history.setdefault("dates", {})

    now = datetime.now(ZoneInfo("America/Chicago"))
    today = now.strftime("%Y-%m-%d")
    cranks = class_ranks(teams)
    dates[today] = {t["school"]: [t.get("ovr_rank"), cranks.get(t["school"])] for t in teams}

    weekly = history.setdefault("weekly", {})
    release_wd = RELEASE_WEEKDAY.get(args.sport)
    if release_wd is not None and now.weekday() == release_wd:
        weekly[today] = dates[today]
        print(f"{today} is release day -- saved this week's snapshot.")

    # Keep only the most recent KEEP_DAYS dates
    for d in sorted(dates)[:-KEEP_DAYS]:
        del dates[d]

    earlier = [d for d in sorted(dates) if d < today]
    # Clear anything from a previous run of this script before rewriting
    for k in ("prev_rank_date", "prev_week_date"):
        ratings.pop(k, None)
    for t in teams:
        for k in ("prev_rank", "prev_class_rank", "prev_week_rank", "prev_week_class_rank"):
            t.pop(k, None)

    if earlier:
        prev_date = earlier[-1]
        prev = dates[prev_date]
        ratings["prev_rank_date"] = prev_date
        moved = 0
        for t in teams:
            p = prev.get(t["school"])
            t["prev_rank"] = p[0] if p else None
            t["prev_class_rank"] = p[1] if p else None
            if p and p[0] != t.get("ovr_rank"):
                moved += 1
        print(f"Compared {today} to {prev_date}: {moved} of {len(teams)} teams changed statewide rank.")
    else:
        print(f"First saved day ({today}) -- arrows start with the next run.")

    earlier_weeks = [d for d in sorted(weekly) if d < today]
    if earlier_weeks:
        wk_date = earlier_weeks[-1]
        wk = weekly[wk_date]
        ratings["prev_week_date"] = wk_date
        for t in teams:
            p = wk.get(t["school"])
            t["prev_week_rank"] = p[0] if p else None
            t["prev_week_class_rank"] = p[1] if p else None
        print(f"Weekly arrows compare to the {wk_date} release.")
    else:
        print("No earlier weekly snapshot yet -- weekly arrows start after the next release day.")

    with open(ratings_path, "w", encoding="utf-8") as f:
        json.dump(ratings, f, indent=2)
    with open(history_path, "w", encoding="utf-8") as f:
        json.dump(history, f, separators=(",", ":"))


if __name__ == "__main__":
    main()
