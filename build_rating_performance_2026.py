"""
Rating Performance - "Outperforming / Underperforming Their Ratings" (v1)
=========================================================================
Interesting Stats page, basketball. The boys and girls basketball repos carry
this same file; only the SPORT line below differs.

WHAT IT MEASURES
For every final game, the team's actual score is compared with the projection
fans saw BEFORE tip-off (the frozen pre-game projection stored in each Matchup
Recap). So "outperformed" means "played better than its rating said it would
going in", not a re-fit with hindsight. (Today's ratings are fitted to these
same games, so measuring against them would push every team toward zero.)

Per game, from that team's point of view:
    OFF delta = points scored          - projected points scored
    DEF delta = projected points allowed - points allowed
    OVR delta = OFF delta + DEF delta          (positive = better than projected)
Each of OFF and DEF is capped at +/-MOV_CAP per game, the same cap the ratings
use, so one blowout of an overmatched opponent can't carry a team's average.

Per team: games, average OFF/DEF/OVR delta, record vs projected wins (sum of
the pre-game win probabilities), and the single best and worst games.

SKIPPED: forfeits, games with no pre-game projection (a team with no rating
yet, early season), and sides that are not MSHSAA-classified (out-of-state /
opt-out teams get no row, though games against them still count for the
Missouri team when the recap carries a projection).

INPUT   matchup_recaps_<sport>_2026/<YYYY-MM-DD>.json  (run the recap step first)
        <sport>_ratings_2026.json                      (current rank/class)
OUTPUT  rating_performance_<sport>_2026.json

Usage:
    python3 build_rating_performance_2026.py
"""

import datetime
import glob
import json
import os
from collections import defaultdict
from zoneinfo import ZoneInfo

SPORT = "girls_basketball"     # <- the only line that differs between the sport repos

SEASON = 2026
RECAPS_DIR = f"matchup_recaps_{SPORT}_2026"
RATINGS_PATH = f"{SPORT}_ratings_2026.json"
OUTPUT_PATH = f"rating_performance_{SPORT}_2026.json"

MOV_CAP = 25          # per-game cap on each of OFF and DEF delta (same as the ratings)
MIN_GAMES = 4         # the page hides teams with fewer projected games than this
CENTRAL = ZoneInfo("America/Chicago")


def capped(x):
    return max(-MOV_CAP, min(MOV_CAP, x))


def load_recaps():
    recaps = []
    for path in sorted(glob.glob(os.path.join(RECAPS_DIR, "*.json"))):
        if os.path.basename(path) == "manifest.json":
            continue
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        recaps.extend(doc.get("recaps", {}).values())
    return recaps


def current_ratings():
    """school -> {ovr_rank, class_rank, classification, ovr/off/def rating}."""
    if not os.path.exists(RATINGS_PATH):
        return {}, None
    with open(RATINGS_PATH, encoding="utf-8") as f:
        doc = json.load(f)
    teams = doc.get("teams", [])
    by_class = defaultdict(list)
    for t in teams:
        by_class[t.get("classification")].append(t)
    class_rank = {}
    for cls, lst in by_class.items():
        lst.sort(key=lambda t: t["ovr_rating"], reverse=True)
        for i, t in enumerate(lst, 1):
            class_rank[t["school"]] = i
    out = {}
    for t in teams:
        out[t["school"]] = {
            "ovr_rank": t.get("ovr_rank"),
            "class_rank": class_rank.get(t["school"]),
            "classification": t.get("classification"),
            "ovr_rating": t.get("ovr_rating"),
            "off_rating": t.get("off_rating"),
            "def_rating": t.get("def_rating"),
        }
    return out, doc.get("last_updated")


def build():
    recaps = load_recaps()
    ratings, ratings_updated = current_ratings()

    teams = {}
    used_games = 0
    last_game_date = None

    for rc in recaps:
        proj = rc.get("projection")
        if not proj or rc.get("forfeit"):
            continue
        sides = rc.get("sides") or []
        if len(sides) != 2:
            continue
        a, b = sides
        if a.get("score") is None or b.get("score") is None:
            continue
        # The recap lists the winner first; raw_winner/raw_loser follow that order.
        # (A tie would have no winner; basketball has none, but be safe.)
        if rc.get("tie"):
            continue
        p_win = proj.get("win_prob_winner")
        used_games += 1
        date = rc.get("date")
        if last_game_date is None or date > last_game_date:
            last_game_date = date

        pairs = (
            (a, b, proj["raw_winner"], proj["raw_loser"], p_win, True),
            (b, a, proj["raw_loser"], proj["raw_winner"],
             None if p_win is None else 1 - p_win, False),
        )
        for me, opp, my_proj, opp_proj, my_p, won in pairs:
            if not me.get("classified"):
                continue
            off_d = capped(me["score"] - my_proj)
            def_d = capped(opp_proj - opp["score"])
            ovr_d = off_d + def_d

            t = teams.get(me["name"])
            if t is None:
                t = teams[me["name"]] = {
                    "school": me["name"],
                    "slug": me.get("slug"),
                    "logo": me.get("logo"),
                    "class": me.get("class"),
                    "games": 0, "wins": 0, "losses": 0,
                    "proj_wins": 0.0,
                    "off_sum": 0.0, "def_sum": 0.0, "ovr_sum": 0.0,
                    "best": None, "worst": None,
                }
            t["games"] += 1
            if won:
                t["wins"] += 1
            else:
                t["losses"] += 1
            if my_p is not None:
                t["proj_wins"] += my_p
            t["off_sum"] += off_d
            t["def_sum"] += def_d
            t["ovr_sum"] += ovr_d

            game = {
                "date": date,
                "opponent": opp["name"],
                "result": "W" if won else "L",
                "score": f"{me['score']}-{opp['score']}",
                "projected": f"{round(my_proj)}-{round(opp_proj)}",
                "ovr_delta": round(ovr_d, 1),
                "recap_id": rc.get("id"),
            }
            if t["best"] is None or ovr_d > t["best"]["ovr_delta"]:
                t["best"] = game
            if t["worst"] is None or ovr_d < t["worst"]["ovr_delta"]:
                t["worst"] = game

    rows = []
    for name, t in teams.items():
        g = t["games"]
        cur = ratings.get(name, {})
        rows.append({
            "school": name,
            "slug": t["slug"],
            "logo": t["logo"],
            "class": cur.get("classification") or t["class"],
            "ovr_rank": cur.get("ovr_rank"),
            "class_rank": cur.get("class_rank"),
            "games": g,
            "record": f"{t['wins']}-{t['losses']}",
            "wins": t["wins"],
            "proj_wins": round(t["proj_wins"], 1),
            "wins_above_proj": round(t["wins"] - t["proj_wins"], 1),
            "off_delta": round(t["off_sum"] / g, 2),
            "def_delta": round(t["def_sum"] / g, 2),
            "ovr_delta": round(t["ovr_sum"] / g, 2),
            "ovr_total": round(t["ovr_sum"], 1),
            "best": t["best"],
            "worst": t["worst"],
        })
    rows.sort(key=lambda r: r["ovr_delta"], reverse=True)

    now = datetime.datetime.now(CENTRAL)
    out = {
        "season": SEASON,
        "sport": SPORT,
        "generated": now.strftime("%B %-d, %Y at %-I:%M %p CT"),
        "ratings_updated": ratings_updated,
        "through_date": last_game_date,
        "min_games": MIN_GAMES,
        "mov_cap": MOV_CAP,
        "games_used": used_games,
        "teams": rows,
    }

    new_text = json.dumps(out, indent=1, ensure_ascii=False)
    # Rewrite only when the team rows change, so a quiet night makes no commit.
    if os.path.exists(OUTPUT_PATH):
        with open(OUTPUT_PATH, encoding="utf-8") as f:
            try:
                old = json.load(f)
            except ValueError:
                old = {}
        if old.get("teams") == rows:
            print(f"{OUTPUT_PATH}: no change ({len(rows)} teams).")
            return
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(new_text)

    shown = [r for r in rows if r["games"] >= MIN_GAMES]
    print(f"Wrote {OUTPUT_PATH}: {len(rows)} teams ({len(shown)} with {MIN_GAMES}+ games), "
          f"{used_games} games, through {last_game_date}")
    for label, lst in (("Top 5 over", shown[:5]), ("Top 5 under", shown[-5:][::-1])):
        print(label)
        for r in lst:
            print(f"   {r['school']:<32} {r['games']:>2} g  OVR {r['ovr_delta']:+6.1f}  "
                  f"OFF {r['off_delta']:+6.1f}  DEF {r['def_delta']:+6.1f}  "
                  f"{r['record']} (proj {r['proj_wins']})")


if __name__ == "__main__":
    build()
