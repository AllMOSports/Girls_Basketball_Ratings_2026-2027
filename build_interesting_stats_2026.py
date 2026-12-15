"""
Interesting Stats page - data builder, basketball (v1)
======================================================
One file per sport repo; the boys and girls basketball repos carry this same
file and only the SPORT line below differs. Writes:

    interesting_stats_<sport>_2026.json

and the Interesting Stats page (one WPCode snippet) draws every section from it.
Replaces build_rating_performance_2026.py: that stat is a section here.

SECTIONS (group -> section, with the views a visitor can switch between)
  Schedule & Outlook
    remaining_sos     Toughest / Easiest remaining regular-season schedule
    win_out           Undefeated teams' chance to finish the regular season
                      unbeaten / any team's chance to win out
    intriguing        Upcoming games (next INTRIGUING_DAYS): Game of the Week
                      index, highest / lowest projected scoring, closest
                      projected, Upset Watch
  Rating Performance
    performance       Out/under-performed the pre-game projection (OVR/OFF/DEF)
  Scoring
    scoring           Points per game, points allowed per game, point differential
                      per game (MSHSAA Season Records, via All_MO_Sports-Data)
  Luck & Resume
    luck              Wins vs expected wins from points for/against
    close_games       Record in games decided by 5 or fewer (or OT)
    best_losses       Best losses / worst wins of the season (game ratings)
    sos_played        Toughest / easiest schedule played so far
    quality_wins      Wins over the statewide top 25 / 50 / 100
    giant_killers     Wins over schools in a bigger class
    district_strength Strongest / weakest districts by average OVR
  Movement & Momentum
    movers            Biggest risers / fallers in the statewide rank this week
    streaks           Longest active win / losing streaks, streaks just snapped
    consistency       Most consistent / most volatile game-to-game
  Upsets
    upsets            Biggest upsets of the season by pre-game win probability
  History
    best_start        Best starts in program history (since 2012-13)
    rivalry_droughts  Upcoming games where one team has lost 5+ straight in the series
    alltime           Where this season's top teams would rank all-time
    scorigami         Final scores never seen before this season
  Postseason Outlook
    district_odds     Each team's chance to win its district (bracket seeded by OVR)
    open_districts    Most wide-open / most lopsided districts

DEFINITIONS USED THROUGHOUT
  strength   current OVR rating; teams without a rating (out of state, opt-out)
             get the Matchup Preview estimate (average of rated opponents' OVR
             + capped margin, lightly shrunk), else the 25th-percentile OVR.
  win prob   the Matchup Preview curve: 1 / (1 + e^(-1.702 * margin / scale)),
             margin = strength difference; scale x1.5 when a side is unrated.
  remaining  unplayed games dated today or later, before the postseason window.

INPUTS (this repo): <sport>_ratings_2026.json, <sport>_games_2026_all.json,
  <sport>_schedule_2026.json, matchup_previews_<sport>_2026.json,
  matchup_recaps_<sport>_2026/*.json, classifications.json, and
  build_matchup_previews_<sport>_2026.py (imported for its shared helpers).
INPUTS (GitHub raw; a section is skipped with a warning if one is unavailable):
  <Sport>_Basketball_Ratings_<y>-<y+1>/<sport>_scoreboard_<y>.csv  (2012-2025 games)
  All_MO_Sports-Data ratings history, scorigami and MSHSAA season-records files.

Usage:  python3 build_interesting_stats_2026.py
"""

import csv
import datetime
import glob
import importlib
import io
import json
import math
import os
import statistics
import urllib.request
from collections import defaultdict
from zoneinfo import ZoneInfo

SPORT = "girls_basketball"     # <- the only line that differs between the sport repos

mp = importlib.import_module(f"build_matchup_previews_{SPORT}_2026")

SEASON = 2026
CENTRAL = ZoneInfo("America/Chicago")
OUTPUT_PATH = f"interesting_stats_{SPORT}_2026.json"
RATINGS_PATH = f"{SPORT}_ratings_2026.json"
GAMES_PATH = f"{SPORT}_games_2026_all.json"
SCHEDULE_PATH = f"{SPORT}_schedule_2026.json"
PREVIEWS_PATH = f"matchup_previews_{SPORT}_2026.json"
RECAPS_DIR = f"matchup_recaps_{SPORT}_2026"
CLASSIFICATIONS_PATH = "classifications.json"

RAW = "https://raw.githubusercontent.com/AllMOSports/{repo}/main/{path}"
SPORT_REPO_PREFIX = "Boys_Basketball_Ratings" if SPORT == "boys_basketball" else "Girls_Basketball_Ratings"
HISTORY_YEARS = range(2012, SEASON)
RATINGS_HISTORY_PATH = {
    "boys_basketball": "output/mshsaa_historical_records/boys_basketball/Boys_Basketball_Ratings_History_2012-2025.json",
    "girls_basketball": "output/mshsaa_historical_records/girls_basketball/girls_basketball_ratings_history_2012-2025.json",
}[SPORT]
SCORIGAMI_PATH = f"output/scorigami/{SPORT}_scorigami.json"
SEASON_RECORDS_PATH = f"output/season_records/{SPORT}_season_records.json"   # MSHSAA Season Records scrape

# Points-for/against exponent for expected wins, fitted on every 2012-2025
# team-season with 10+ games (least squares on wins).
PYTH_EXP = {"boys_basketball": 4.8, "girls_basketball": 4.0}[SPORT]
MOV_CAP = 25                  # per-game cap, same as the ratings
CLOSE_MARGIN = 5              # a "close game": decided by 5 or fewer, or overtime
INTRIGUING_DAYS = 21          # upcoming-games window (same as the Matchup Previews)
STREAK_SNAP_MIN = 4           # a snapped streak must have been at least this long...
STREAK_SNAP_DAYS = 7          # ...and ended within this many days of the latest game
DROUGHT_MIN = 5               # rivalry drought: 5+ straight losses in the series
UNRATED_SCALE_FACTOR = 1.5

MIN_GAMES = {"performance": 4, "luck": 5, "close_games": 2, "consistency": 6,
             "sos_played": 4, "best_start": 4, "scoring": 3}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def fetch(repo, path, as_json=True):
    url = RAW.format(repo=repo, path=path)
    with urllib.request.urlopen(url, timeout=60) as r:
        text = r.read().decode("utf-8")
    return json.loads(text) if as_json else text


def r1(x):
    return None if x is None else round(x, 1)


def r2(x):
    return None if x is None else round(x, 2)


def r3(x):
    return None if x is None else round(x, 3)


def season_label(y):
    return f"{y}-{str(y + 1)[2:]}"


def is_placeholder(name):
    return (name or "").strip().lower() in {"tbd", "tba", "bye", ""}


def section(sid, group, title, blurb, columns, rows, views, extra=None):
    out = {"id": sid, "group": group, "title": title, "blurb": blurb,
           "columns": columns, "views": views, "rows": rows}
    if extra:
        out.update(extra)
    return out


def col(k, h, f="num", **kw):
    c = {"k": k, "h": h, "f": f}
    c.update(kw)
    return c


def view(label, sort, direction="desc", where=None, highlight=None):
    v = {"label": label, "sort": sort, "dir": direction}
    if where:
        v["where"] = where           # {"key": ..., "eq"/"gte"/"lte": value}
    if highlight:
        v["hl"] = highlight
    return v


# ---------------------------------------------------------------------------
# load this season
# ---------------------------------------------------------------------------

def load_season():
    ratings_doc = load_json(RATINGS_PATH)
    teams = ratings_doc["teams"]
    rated = {t["school"]: t for t in teams}
    ovr = {n: t["ovr_rating"] for n, t in rated.items()}

    by_class = defaultdict(list)
    for t in teams:
        by_class[t["classification"]].append(t)
    class_rank, class_size = {}, {}
    for c, lst in by_class.items():
        lst.sort(key=lambda t: -t["ovr_rating"])
        class_size[c] = len(lst)
        for i, t in enumerate(lst, 1):
            class_rank[t["school"]] = i

    games = load_json(GAMES_PATH)
    strength = dict(ovr)
    strength.update({k: v for k, v in mp.estimate_unrated(games, ovr).items() if k not in ovr})
    vals = sorted(ovr.values())
    fallback = vals[len(vals) // 4] if vals else 0.0

    previews = load_json(PREVIEWS_PATH) if os.path.exists(PREVIEWS_PATH) else {}
    pv_teams = previews.get("teams", {})
    schedule = load_json(SCHEDULE_PATH)["teams"] if os.path.exists(SCHEDULE_PATH) else {}
    classif = load_json(CLASSIFICATIONS_PATH)["teams"]
    return {
        "doc": ratings_doc, "rated": rated, "ovr": ovr, "class_rank": class_rank,
        "class_size": class_size, "games": games, "strength": strength,
        "fallback": fallback, "pv_teams": pv_teams, "schedule": schedule,
        "classif": classif, "L": mp.league_average_for(ratings_doc),
    }


def win_prob(S, a, b):
    sa = S["strength"].get(a, S["fallback"])
    sb = S["strength"].get(b, S["fallback"])
    scale = mp.MARGIN_PROB_SCALE
    if a not in S["ovr"] or b not in S["ovr"]:
        scale *= UNRATED_SCALE_FACTOR
    return mp.win_prob_from_margin(sa - sb, scale)


def team_results(S):
    """name -> chronological list of completed games (forfeits flagged)."""
    res = defaultdict(list)
    for g in S["games"]:
        if g.get("score1") is None or g.get("score2") is None:
            continue
        if is_placeholder(g["team1"]) or is_placeholder(g["team2"]):
            continue
        for me, opp, ms, os_ in ((g["team1"], g["team2"], g["score1"], g["score2"]),
                                 (g["team2"], g["team1"], g["score2"], g["score1"])):
            if ms == os_:
                continue
            res[me].append({"date": g["date"], "opp": opp, "pf": ms, "pa": os_,
                            "won": ms > os_,
                            # 1-0 / 2-0 style scores are forfeits even when not flagged
                            "forfeit": bool(g.get("forfeit")) or max(ms, os_) <= 2,
                            "ot": bool(g.get("overtime"))})
    for v in res.values():
        v.sort(key=lambda x: x["date"])
    return res


def remaining_games(S, today):
    """name -> list of upcoming regular-season games (opp, date)."""
    rem = defaultdict(list)
    seen = set()
    for g in S["games"]:
        if g.get("score1") is not None or g.get("score2") is not None:
            continue
        if g["date"] < today or mp.in_postseason_window(g["date"]):
            continue
        if is_placeholder(g["team1"]) or is_placeholder(g["team2"]):
            continue
        k = (g["date"], frozenset((g["team1"], g["team2"])))
        if k in seen:
            continue
        seen.add(k)
        rem[g["team1"]].append({"date": g["date"], "opp": g["team2"]})
        rem[g["team2"]].append({"date": g["date"], "opp": g["team1"]})
    return rem


def team_info(S, name):
    """Compact team record for the page's team dictionary."""
    t = S["rated"].get(name)
    pv = S["pv_teams"].get(name, {})
    slug = pv.get("slug") or mp.make_slug(name)
    info = {"s": slug, "l": pv.get("logo") or mp.LOGO_URL.format(slug=slug)}
    if t:
        info.update({"c": t["classification"], "d": t.get("district"), "r": t["ovr_rank"],
                     "cr": S["class_rank"].get(name), "o": t["ovr_rating"]})
    elif pv.get("class"):
        info["c"] = pv.get("class")
    return info


def record_str(w, l):
    return f"{w}-{l}"


# ---------------------------------------------------------------------------
# sections
# ---------------------------------------------------------------------------

def sec_remaining(S, res, rem):
    top25 = {n for n, t in S["rated"].items() if t["ovr_rank"] <= 25}
    rows = []
    for name in S["rated"]:
        games = rem.get(name, [])
        if not games:
            continue
        opp_str = [S["strength"].get(g["opp"], S["fallback"]) for g in games]
        ps = [win_prob(S, name, g["opp"]) for g in games]
        done = res.get(name, [])
        w = sum(1 for x in done if x["won"])
        rows.append({"t": name, "rec": record_str(w, len(done) - w), "rem": len(games),
                     "opp": r2(sum(opp_str) / len(opp_str)),
                     "t25": sum(1 for g in games if g["opp"] in top25),
                     "xw": r1(sum(ps)), "xl": r1(len(games) - sum(ps))})
    rows.sort(key=lambda r: -r["opp"])
    for i, r in enumerate(rows, 1):
        r["rk"] = i
    return section(
        "remaining_sos", "Schedule & Outlook", "Toughest Remaining Schedule",
        "Average rating of each team's remaining regular-season opponents (higher = tougher), "
        "with how many of those games are against the statewide top 25 and the wins the ratings expect.",
        [col("t", "Team", "team"), col("opp", "Opp Avg OVR", "sign1"), col("rk", "Rank", "int"),
         col("rem", "Games Left", "int"), col("t25", "vs Top 25", "int"),
         col("rec", "Record", "text"), col("xw", "Proj W", "dec1"), col("xl", "Proj L", "dec1")],
        rows,
        [view("Toughest", "opp", "desc", highlight="opp"), view("Easiest", "opp", "asc", highlight="opp")])


def sec_win_out(S, res, rem):
    rows = []
    for name in S["rated"]:
        games = rem.get(name, [])
        done = res.get(name, [])
        if not done:
            continue
        w = sum(1 for x in done if x["won"])
        l = len(done) - w
        p = 1.0
        hardest, hardest_p = None, 2.0
        for g in games:
            q = win_prob(S, name, g["opp"])
            p *= q
            if q < hardest_p:
                hardest, hardest_p = g, q
        row = {"t": name, "rec": record_str(w, l), "l": l, "rem": len(games), "p": r3(p),
               "unb": 1 if l == 0 else 0}
        if hardest:
            row["test"] = f"{hardest['opp']} ({datetime.date.fromisoformat(hardest['date']).strftime('%b %-d')})"
            row["tp"] = r3(hardest_p)
        rows.append(row)
    return section(
        "win_out", "Schedule & Outlook", "Win-Out Watch",
        "Chance of winning every remaining regular-season game, multiplying the pre-game win "
        "probability of each one. \"Undefeated\" shows only teams without a loss yet, so it's each "
        "one's chance to finish the regular season unbeaten.",
        [col("t", "Team", "team"), col("p", "Win-Out Chance", "pct"), col("rec", "Record", "text"),
         col("rem", "Games Left", "int"), col("test", "Toughest Test", "text"), col("tp", "Win Prob", "pct")],
        rows,
        [view("Undefeated: finish unbeaten", "p", "desc", where={"key": "unb", "eq": 1}, highlight="p"),
         view("Any record: win out", "p", "desc", highlight="p")])


def sec_intriguing(S, today):
    last_day = (datetime.date.fromisoformat(today) + datetime.timedelta(days=INTRIGUING_DAYS)).isoformat()
    rated = S["rated"]
    n_rated = len(rated)
    rows = []
    seen = set()
    for g in S["games"]:
        if g.get("score1") is not None or g.get("score2") is not None:
            continue
        a, b = g["team1"], g["team2"]
        if g["date"] < today or g["date"] > last_day:
            continue
        if a not in rated or b not in rated:
            continue
        k = (g["date"], frozenset((a, b)))
        if k in seen:
            continue
        seen.add(k)
        ta, tb = rated[a], rated[b]
        fa, fb, sa, sb, pa = mp.projection(ta["off_rating"], ta["def_rating"],
                                           tb["off_rating"], tb["def_rating"], S["L"])
        # Order favorite first
        if pa < 0.5:
            a, b, sa, sb, fa, fb, pa = b, a, sb, sa, fb, fa, 1 - pa
            ta, tb = tb, ta
        # Game of the Week index (0-100): how good both teams are x how close it should be
        pct_a = 1 - (ta["ovr_rank"] - 1) / n_rated
        pct_b = 1 - (tb["ovr_rank"] - 1) / n_rated
        quality = (pct_a * pct_b) ** 0.5
        closeness = 1 - abs(2 * pa - 1)
        idx = 100 * quality ** 2 * (0.35 + 0.65 * closeness)
        rows.append({"date": g["date"], "a": a, "b": b, "proj": f"{sa}-{sb}",
                     "tot": round(fa + fb, 1), "mar": round(fa - fb, 1),
                     "fp": r3(pa), "dp": r3(1 - pa), "idx": round(idx, 1),
                     "ra": ta["ovr_rank"], "rb": tb["ovr_rank"],
                     "cls": sorted({ta["classification"], tb["classification"]}),
                     "fav25": 1 if ta["ovr_rank"] <= 25 else 0})
    return section(
        "intriguing", "Schedule & Outlook", "Most Intriguing Games",
        f"Games in the next {INTRIGUING_DAYS} days between two rated teams, from the same projection as the "
        "Matchup Preview. The Game of the Week index (0-100) rewards two highly ranked teams in a close "
        "projected game. Upset Watch lists top-25 favorites with the most vulnerable projections.",
        [col("date", "Date", "date"), col("a", "Favorite", "team"), col("b", "Underdog", "team"),
         col("proj", "Projected", "text"), col("fp", "Fav Win %", "pct"), col("dp", "Dog Win %", "pct"),
         col("tot", "Proj Total", "dec1"), col("idx", "GOTW Index", "dec1")],
        rows,
        [view("Game of the Week index", "idx", "desc", highlight="idx"),
         view("Highest-scoring projected", "tot", "desc", highlight="tot"),
         view("Lowest-scoring projected", "tot", "asc", highlight="tot"),
         view("Closest projected", "fp", "asc", highlight="fp"),
         view("Upset Watch (top-25 favorites)", "dp", "desc", where={"key": "fav25", "eq": 1}, highlight="dp")],
        extra={"kind": "games"})


def load_recaps():
    out = []
    for path in sorted(glob.glob(os.path.join(RECAPS_DIR, "*.json"))):
        if os.path.basename(path) == "manifest.json":
            continue
        out.extend(load_json(path).get("recaps", {}).values())
    return out


def sec_performance(S, recaps):
    teams = {}
    for rc in recaps:
        proj = rc.get("projection")
        if not proj or rc.get("forfeit") or rc.get("tie"):
            continue
        sides = rc.get("sides") or []
        if len(sides) != 2:
            continue
        a, b = sides
        if a.get("score") is None or b.get("score") is None:
            continue
        p_win = proj.get("win_prob_winner")
        for me, opp, my_proj, opp_proj, my_p, won in (
                (a, b, proj["raw_winner"], proj["raw_loser"], p_win, True),
                (b, a, proj["raw_loser"], proj["raw_winner"], None if p_win is None else 1 - p_win, False)):
            if not me.get("classified") or me["name"] not in S["rated"]:
                continue
            off_d = max(-MOV_CAP, min(MOV_CAP, me["score"] - my_proj))
            def_d = max(-MOV_CAP, min(MOV_CAP, opp_proj - opp["score"]))
            t = teams.setdefault(me["name"], {"g": 0, "w": 0, "pw": 0.0, "off": 0.0, "def": 0.0,
                                              "best": None, "worst": None})
            t["g"] += 1
            t["w"] += 1 if won else 0
            t["pw"] += my_p or 0
            t["off"] += off_d
            t["def"] += def_d
            game = {"txt": f"{'W' if won else 'L'} {me['score']}-{opp['score']} vs {opp['name']} "
                           f"(proj {round(my_proj)}-{round(opp_proj)})", "d": round(off_d + def_d, 1)}
            if t["best"] is None or game["d"] > t["best"]["d"]:
                t["best"] = game
            if t["worst"] is None or game["d"] < t["worst"]["d"]:
                t["worst"] = game
    rows = []
    for name, t in teams.items():
        if t["g"] < MIN_GAMES["performance"]:
            continue
        g = t["g"]
        rows.append({"t": name, "ovr": r1((t["off"] + t["def"]) / g), "off": r1(t["off"] / g),
                     "def": r1(t["def"] / g), "g": g, "rec": record_str(t["w"], g - t["w"]),
                     "pw": r1(t["pw"]), "best": f"{t['best']['txt']} {t['best']['d']:+.1f}",
                     "worst": f"{t['worst']['txt']} {t['worst']['d']:+.1f}"})
    return section(
        "performance", "Rating Performance", "Beating (and Missing) the Projections",
        "Average points per game each team beat or missed the projection fans saw before tip-off. "
        "OFF = points scored minus projected; DEF = projected points allowed minus points allowed; "
        f"OVR = both. Capped at {MOV_CAP} per game each; forfeits and games with no pre-game projection "
        f"(mostly opening week) aren't counted. Teams with {MIN_GAMES['performance']}+ graded games.",
        [col("t", "Team", "team"), col("ovr", "OVR +/-", "sign1"), col("off", "OFF +/-", "sign1"),
         col("def", "DEF +/-", "sign1"), col("g", "G", "int"), col("rec", "Record", "text"),
         col("pw", "Proj W", "dec1"), col("best", "Best Game vs Projection", "text", show_on="desc"),
         col("worst", "Worst Game vs Projection", "text", show_on="asc")],
        rows,
        [view("Outperformed: OVR", "ovr", "desc", highlight="ovr"),
         view("Underperformed: OVR", "ovr", "asc", highlight="ovr"),
         view("Outperformed: OFF", "off", "desc", highlight="off"),
         view("Underperformed: OFF", "off", "asc", highlight="off"),
         view("Outperformed: DEF", "def", "desc", highlight="def"),
         view("Underperformed: DEF", "def", "asc", highlight="def")])


def sec_luck(S, res):
    rows = []
    for name in S["rated"]:
        games = [x for x in res.get(name, []) if not x["forfeit"]]
        if len(games) < MIN_GAMES["luck"]:
            continue
        pf = sum(x["pf"] for x in games)
        pa = sum(x["pa"] for x in games)
        if pf <= 0 or pa <= 0:
            continue
        w = sum(1 for x in games if x["won"])
        n = len(games)
        xw = n / (1 + (pa / pf) ** PYTH_EXP)
        rows.append({"t": name, "rec": record_str(w, n - w), "xrec": f"{xw:.1f}-{n - xw:.1f}",
                     "luck": r1(w - xw), "ppg": r1(pf / n), "papg": r1(pa / n), "mov": r1((pf - pa) / n)})
    return section(
        "luck", "Luck & Résumé", "Luckiest & Unluckiest Teams",
        "Actual wins minus the wins a team's points scored and allowed usually produce "
        f"(a Pythagorean expectation, exponent {PYTH_EXP}, fitted on every Missouri team-season since 2012-13). "
        "Lucky teams tend to come back to earth; unlucky ones tend to bounce back. Forfeits excluded.",
        [col("t", "Team", "team"), col("luck", "Wins vs Expected", "sign1"), col("rec", "Record", "text"),
         col("xrec", "Expected Record", "text"), col("mov", "Margin", "sign1"),
         col("ppg", "PPG", "dec1"), col("papg", "Opp PPG", "dec1")],
        rows,
        [view("Luckiest", "luck", "desc", highlight="luck"), view("Unluckiest", "luck", "asc", highlight="luck")])


def sec_close(S, res):
    rows = []
    for name in S["rated"]:
        cg = [x for x in res.get(name, []) if not x["forfeit"]
              and (abs(x["pf"] - x["pa"]) <= CLOSE_MARGIN or x["ot"])]
        if len(cg) < MIN_GAMES["close_games"]:
            continue
        w = sum(1 for x in cg if x["won"])
        allg = res.get(name, [])
        aw = sum(1 for x in allg if x["won"])
        rows.append({"t": name, "crec": record_str(w, len(cg) - w), "net": w - (len(cg) - w),
                     "pct": r3(w / len(cg)), "n": len(cg), "ot": sum(1 for x in cg if x["ot"]),
                     "rec": record_str(aw, len(allg) - aw)})
    return section(
        "close_games", "Luck & Résumé", "Clutch Watch: Close-Game Records",
        f"Record in games decided by {CLOSE_MARGIN} points or fewer, or in overtime "
        f"({MIN_GAMES['close_games']}+ close games). Sorted by wins minus losses in those games.",
        [col("t", "Team", "team"), col("crec", "Close Record", "text"), col("net", "Net", "signint"),
         col("pct", "Win %", "pct"), col("n", "Close Games", "int"), col("ot", "OT Games", "int"),
         col("rec", "Overall", "text")],
        rows,
        [view("Best in close games", "net", "desc", highlight="net"),
         view("Worst in close games", "net", "asc", highlight="net")])


def game_rating(S, opp, pf, pa):
    return S["strength"].get(opp, S["fallback"]) + max(-MOV_CAP, min(MOV_CAP, pf - pa))


def sec_best_losses(S, res, keep=400):
    losses, escapes = [], []
    for name in S["rated"]:
        own = S["ovr"][name]
        for x in res.get(name, []):
            if x["forfeit"]:
                continue
            opp_s = S["strength"].get(x["opp"], S["fallback"])
            row = {"date": x["date"], "t": name, "o": x["opp"],
                   "res": f"{'W' if x['won'] else 'L'} {x['pf']}-{x['pa']}" + (" (OT)" if x["ot"] else ""),
                   "or": S["rated"].get(x["opp"], {}).get("ovr_rank"),
                   "gr": r1(game_rating(S, x["opp"], x["pf"], x["pa"])),
                   "em": r1(own - opp_s), "win": 1 if x["won"] else 0}
            if not x["won"]:
                losses.append(row)
            elif x["pf"] - x["pa"] <= CLOSE_MARGIN or x["ot"]:
                if own - opp_s > 0:
                    escapes.append(row)
    losses.sort(key=lambda r: -r["gr"])
    escapes.sort(key=lambda r: -r["em"])
    return section(
        "best_losses", "Luck & Résumé", "Best Losses & Narrowest Escapes",
        "Best Losses: each loss gets a game rating (the opponent's current OVR plus the final margin, "
        f"capped at {MOV_CAP}), and these are the highest-rated showings in defeat. Narrowest Escapes: "
        f"wins by {CLOSE_MARGIN} or fewer (or in overtime) by the team the ratings favored by the most "
        "(\"Expected Margin\"). Both use today's ratings.",
        [col("date", "Date", "date"), col("t", "Team", "team"), col("res", "Result", "text"),
         col("o", "Opponent", "team"), col("or", "Opp Rank", "rank"), col("gr", "Game Rating", "sign1"),
         col("em", "Expected Margin", "sign1")],
        losses[:keep] + escapes[:keep],
        [view("Best losses", "gr", "desc", where={"key": "win", "eq": 0}, highlight="gr"),
         view("Narrowest escapes", "em", "desc", where={"key": "win", "eq": 1}, highlight="em")],
        extra={"class_key": "t"})


def sec_sos_played(S, res):
    rank = {n: t["ovr_rank"] for n, t in S["rated"].items()}
    rows = []
    for name in S["rated"]:
        games = [x for x in res.get(name, []) if not x["forfeit"]]
        if len(games) < MIN_GAMES["sos_played"]:
            continue
        opp = [S["strength"].get(x["opp"], S["fallback"]) for x in games]
        w = sum(1 for x in games if x["won"])
        rows.append({"t": name, "sos": r2(sum(opp) / len(opp)), "g": len(games),
                     "rec": record_str(w, len(games) - w),
                     "t50": sum(1 for x in games if rank.get(x["opp"], 999) <= 50)})
    rows.sort(key=lambda r: -r["sos"])
    for i, r in enumerate(rows, 1):
        r["rk"] = i
    return section(
        "sos_played", "Luck & Résumé", "Toughest Schedule Played",
        "Average current rating of the opponents each team has already played "
        f"({MIN_GAMES['sos_played']}+ games). Pair it with Toughest Remaining Schedule for the full picture.",
        [col("t", "Team", "team"), col("sos", "Opp Avg OVR", "sign1"), col("rk", "Rank", "int"),
         col("g", "G", "int"), col("rec", "Record", "text"), col("t50", "Games vs Top 50", "int")],
        rows,
        [view("Toughest", "sos", "desc", highlight="sos"), view("Easiest", "sos", "asc", highlight="sos")])


def sec_quality_wins(S, res):
    rank = {n: t["ovr_rank"] for n, t in S["rated"].items()}
    rows = []
    for name in S["rated"]:
        wins = [x for x in res.get(name, []) if x["won"] and not x["forfeit"] and x["opp"] in rank]
        if not wins:
            continue
        best = min(wins, key=lambda x: rank[x["opp"]])
        row = {"t": name, "w25": sum(1 for x in wins if rank[x["opp"]] <= 25),
               "w50": sum(1 for x in wins if rank[x["opp"]] <= 50),
               "w100": sum(1 for x in wins if rank[x["opp"]] <= 100),
               "best": f"#{rank[best['opp']]} {best['opp']} ({best['pf']}-{best['pa']})"}
        if row["w100"] == 0:
            continue
        done = res.get(name, [])
        w = sum(1 for x in done if x["won"])
        row["rec"] = record_str(w, len(done) - w)
        row["k25"] = row["w25"] * 10000 + row["w50"] * 100 + row["w100"]
        row["k50"] = row["w50"] * 10000 + row["w25"] * 100 + row["w100"]
        row["k100"] = row["w100"] * 10000 + row["w50"] * 100 + row["w25"]
        rows.append(row)
    return section(
        "quality_wins", "Luck & Résumé", "Quality Wins",
        "Wins over teams in the current statewide top 25, top 50 and top 100 (rank as of today), "
        "with each team's best win.",
        [col("t", "Team", "team"), col("w25", "Top-25 Wins", "int"), col("w50", "Top-50 Wins", "int"),
         col("w100", "Top-100 Wins", "int"), col("rec", "Record", "text"), col("best", "Best Win", "text")],
        rows,
        [view("Most top-25 wins", "k25", "desc", highlight="w25"),
         view("Most top-50 wins", "k50", "desc", highlight="w50"),
         view("Most top-100 wins", "k100", "desc", highlight="w100")])


def sec_giant_killers(S, res):
    rated = S["rated"]
    rows = []
    for name, t in rated.items():
        my_c = t["classification"]
        games = [x for x in res.get(name, []) if not x["forfeit"] and x["opp"] in rated
                 and rated[x["opp"]]["classification"] > my_c]
        wins = [x for x in games if x["won"]]
        if not wins:
            continue
        best = max(wins, key=lambda x: (rated[x["opp"]]["classification"] - my_c,
                                        rated[x["opp"]]["ovr_rating"]))
        bc = rated[best["opp"]]["classification"]
        rows.append({"t": name, "w": len(wins), "rec": record_str(len(wins), len(games) - len(wins)),
                     "gap": sum(rated[x["opp"]]["classification"] - my_c for x in wins),
                     "w2": sum(1 for x in wins if rated[x["opp"]]["classification"] - my_c >= 2),
                     "best": f"{best['opp']} (Class {bc}, {best['pf']}-{best['pa']})",
                     "k": len(wins) * 1000 + sum(rated[x["opp"]]["classification"] - my_c for x in wins)})
    return section(
        "giant_killers", "Luck & Résumé", "Giant Killers",
        "Wins over Missouri schools in a bigger classification. \"Classes Climbed\" adds up the "
        "class gap across those wins (a Class 2 win over a Class 5 team counts 3).",
        [col("t", "Team", "team"), col("w", "Wins vs Bigger Classes", "int"),
         col("rec", "Record vs Bigger", "text"), col("w2", "Wins 2+ Classes Up", "int"),
         col("gap", "Classes Climbed", "int"), col("best", "Biggest Win", "text")],
        rows,
        [view("Most wins over bigger schools", "k", "desc", highlight="w"),
         view("Most classes climbed", "gap", "desc", highlight="gap")])


def sec_district_strength(S):
    groups = defaultdict(list)
    for name, t in S["rated"].items():
        groups[(t["classification"], t.get("district"))].append(t)
    rows = []
    for (c, d), lst in groups.items():
        if d is None:
            continue
        lst.sort(key=lambda t: -t["ovr_rating"])
        avg = sum(t["ovr_rating"] for t in lst) / len(lst)
        rows.append({"grp": f"Class {c} District {d}", "c": c, "avg": r2(avg), "n": len(lst),
                     "top": lst[0]["school"], "top100": sum(1 for t in lst if t["ovr_rank"] <= 100),
                     "gap": r1(lst[0]["ovr_rating"] - (lst[1]["ovr_rating"] if len(lst) > 1 else lst[0]["ovr_rating"]))})
    return section(
        "district_strength", "Luck & Résumé", "District Strength Rankings",
        "Average current OVR of every rated team in each MSHSAA district, with the district's "
        "top team and how many teams sit in the statewide top 100.",
        [col("grp", "District", "text"), col("avg", "Avg OVR", "sign1"), col("n", "Teams", "int"),
         col("top100", "In Top 100", "int"), col("top", "Top Team", "team"), col("gap", "Gap #1 to #2", "dec1")],
        rows,
        [view("Strongest", "avg", "desc", highlight="avg"), view("Weakest", "avg", "asc", highlight="avg")],
        extra={"class_key": "c"})


def sec_movers(S):
    rows = []
    for name, t in S["rated"].items():
        prev = t.get("prev_week_rank")
        if not prev:
            continue
        pc = t.get("prev_week_class_rank")
        rows.append({"t": name, "chg": prev - t["ovr_rank"], "now": t["ovr_rank"], "prev": prev,
                     "cchg": (pc - S["class_rank"][name]) if pc else None})
    return section(
        "movers", "Movement & Momentum", "Biggest Risers & Fallers",
        f"Change in statewide rank since {S['doc'].get('prev_week_date', 'last week')}.",
        [col("t", "Team", "team"), col("chg", "Spots", "signint"), col("now", "Rank Now", "rank"),
         col("prev", "Last Week", "rank"), col("cchg", "Class Rank Change", "signint")],
        rows,
        [view("Biggest risers", "chg", "desc", highlight="chg"), view("Biggest fallers", "chg", "asc", highlight="chg")])


def sec_streaks(S, res):
    rows = []
    latest = max((x["date"] for v in res.values() for x in v), default=None)
    cutoff = ((datetime.date.fromisoformat(latest) - datetime.timedelta(days=STREAK_SNAP_DAYS)).isoformat()
              if latest else None)
    for name in S["rated"]:
        games = res.get(name, [])
        if not games:
            continue
        cur = games[-1]["won"]
        n = 0
        for x in reversed(games):
            if x["won"] != cur:
                break
            n += 1
        w = sum(1 for x in games if x["won"])
        row = {"t": name, "rec": record_str(w, len(games) - w), "last": games[-1]["date"],
               "ws": n if cur else 0, "ls": 0 if cur else n, "snap": 0}
        # snapped: a streak of STREAK_SNAP_MIN+ ended by a game in the last week
        if len(games) > n and cutoff:
            ender = games[len(games) - n]          # first game of the current run
            if ender["date"] >= cutoff:
                prev_res = games[len(games) - n - 1]["won"]
                m = 0
                for x in reversed(games[:len(games) - n]):
                    if x["won"] != prev_res:
                        break
                    m += 1
                if m >= STREAK_SNAP_MIN:
                    row["snap"] = m
                    row["snaptxt"] = (f"{m}-game {'win' if prev_res else 'losing'} streak ended by "
                                      f"{ender['opp']} ({ender['pf']}-{ender['pa']})")
                    row["snapw"] = 1 if prev_res else 0
        rows.append(row)
    return section(
        "streaks", "Movement & Momentum", "Streaks",
        f"Active win and losing streaks, plus streaks of {STREAK_SNAP_MIN}+ games that ended in the "
        f"last {STREAK_SNAP_DAYS} days of games.",
        [col("t", "Team", "team"), col("ws", "Win Streak", "int"), col("ls", "Losing Streak", "int"),
         col("rec", "Record", "text"), col("last", "Last Game", "date"),
         col("snaptxt", "Snapped Streak", "text")],
        rows,
        [view("Longest win streaks", "ws", "desc", where={"key": "ws", "gte": 1}, highlight="ws"),
         view("Longest losing streaks", "ls", "desc", where={"key": "ls", "gte": 1}, highlight="ls"),
         view("Win streaks snapped", "snap", "desc", where={"key": "snapw", "eq": 1}, highlight="snaptxt"),
         view("Losing streaks snapped", "snap", "desc", where={"key": "snapw", "eq": 0}, highlight="snaptxt")])


def sec_consistency(S):
    rows = []
    for name in S["rated"]:
        d = [x["ovr_delta"] for x in S["schedule"].get(name, [])
             if x.get("ovr_delta") is not None and not x.get("forfeit")]
        if len(d) < MIN_GAMES["consistency"]:
            continue
        d = [max(-2 * MOV_CAP, min(2 * MOV_CAP, v)) for v in d]
        rows.append({"t": name, "sd": r1(statistics.pstdev(d)), "g": len(d),
                     "hi": r1(max(d)), "lo": r1(min(d)), "rng": r1(max(d) - min(d))})
    return section(
        "consistency", "Movement & Momentum", "Most Consistent & Most Volatile",
        "How much each team's game-by-game performance swings around its own rating (standard deviation "
        "of points better or worse than projected, using today's ratings). Volatile teams make the best "
        f"upset picks, in both directions. {MIN_GAMES['consistency']}+ games.",
        [col("t", "Team", "team"), col("sd", "Swing (SD)", "dec1"), col("g", "G", "int"),
         col("hi", "Best Game", "sign1"), col("lo", "Worst Game", "sign1"), col("rng", "Range", "dec1")],
        rows,
        [view("Most consistent", "sd", "asc", highlight="sd"), view("Most volatile", "sd", "desc", highlight="sd")])


def sec_upsets(S, recaps):
    rows = []
    for rc in recaps:
        proj = rc.get("projection")
        if not proj or rc.get("forfeit") or rc.get("tie"):
            continue
        p = proj.get("win_prob_winner")
        if p is None or p >= 0.5:
            continue
        w, l = rc["sides"]
        rows.append({"date": rc["date"], "w": w["name"], "l": l["name"],
                     "score": f"{w['score']}-{l['score']}",
                     "proj": f"{proj['score_loser']}-{proj['score_winner']}",
                     "p": r3(p), "cls": sorted({c for c in (w.get("class"), l.get("class")) if c}),
                     "lr": l.get("ovr_rank")})
    return section(
        "upsets", "Upsets", "Biggest Upsets of the Season",
        "Wins by the team the ratings gave the smallest chance before tip-off (the same odds shown on "
        "the Matchup Preview). The Projected column shows the underdog's projected score first.",
        [col("date", "Date", "date"), col("w", "Winner", "team"), col("l", "Loser", "team"),
         col("score", "Final", "text"), col("proj", "Projected", "text"), col("p", "Winner's Odds", "pct")],
        rows,
        [view("Biggest upsets", "p", "asc", highlight="p")],
        extra={"kind": "games"})


SCORING_MAX_PPG = 120        # no Missouri team averages this; anything above is a typo on MSHSAA's page
SCORING_MAX_GAP = 20         # per-game gap vs our own game-by-game totals that flags a bad MSHSAA entry


def sec_scoring(S, records, res):
    """Points per game, points allowed per game and point differential per game,
    straight from MSHSAA's Season Records page (as scraped nightly into
    All_MO_Sports-Data). Official MSHSAA numbers, so they can differ slightly
    from game-by-game totals elsewhere on the site."""
    rows, skipped = [], []
    for t in records.get("teams", []):
        g = t.get("games_played") or 0
        if g < MIN_GAMES["scoring"]:
            continue
        if t.get("points_for") is None or t.get("points_against") is None:
            continue
        # MSHSAA counts forfeits (scored 1-0) as games, which drags averages down.
        # Take them out of MSHSAA's own totals before dividing.
        ff = [x for x in res.get(t["school"], []) if x["forfeit"]]
        g_played = g - len(ff)
        if g_played < MIN_GAMES["scoring"]:
            continue
        t = dict(t)
        t["points_for"] -= sum(x["pf"] for x in ff)
        t["points_against"] -= sum(x["pa"] for x in ff)
        t["ppg"] = t["points_for"] / g_played
        t["oppg"] = t["points_against"] / g_played
        t["mov"] = t["ppg"] - t["oppg"]
        t["ff"] = len(ff)
        g = g_played
        # Sanity check against our own game-by-game scores (forfeits excluded)
        mine = [x for x in res.get(t["school"], []) if not x["forfeit"]]
        bad = max(t["ppg"], t["oppg"]) > SCORING_MAX_PPG
        if len(mine) >= MIN_GAMES["scoring"]:
            my_ppg = sum(x["pf"] for x in mine) / len(mine)
            my_oppg = sum(x["pa"] for x in mine) / len(mine)
            if abs(my_ppg - t["ppg"]) > SCORING_MAX_GAP or abs(my_oppg - t["oppg"]) > SCORING_MAX_GAP:
                bad = True
        if bad:
            skipped.append(f"{t['school']} (MSHSAA shows {t['ppg']} PPG / {t['oppg']} Opp PPG)")
            continue
        mov = t.get("mov")
        if mov is None:
            mov = t["ppg"] - t["oppg"]
        rows.append({"t": t["school"], "c": t.get("classification_code"),
                     "ppg": r1(t["ppg"]), "oppg": r1(t["oppg"]), "mov": r1(mov), "g": g,
                     "rec": record_str(t.get("wins") or 0, t.get("losses") or 0),
                     "ff": t["ff"] or None,
                     "pf": t.get("points_for"), "pa": t.get("points_against")})
    for s_ in skipped:
        print(f"  WARNING: scoring - left out {s_}: doesn't match the game-by-game scores")
    scraped = (records.get("scraped_at") or "")[:10]
    return section(
        "scoring", "Scoring", "Points Per Game Leaders",
        "Points scored per game, points allowed per game and point differential per game, from MSHSAA's "
        f"official Season Records page{(' (as of ' + scraped + ')') if scraped else ''}. "
        "Forfeits are taken out (MSHSAA counts them as 1-0 games), so G is games actually played and the "
        "record still includes forfeits. "
        f"Teams with {MIN_GAMES['scoring']}+ games played. A team is left out when MSHSAA's totals are far off "
        "its game-by-game scores (usually a mistyped score on MSHSAA's page).",
        [col("t", "Team", "team"), col("ppg", "PPG", "dec1"), col("oppg", "Opp PPG", "dec1"),
         col("mov", "Diff Per Game", "sign1"), col("g", "G", "int"), col("rec", "Record", "text"),
         col("pf", "Points For", "int"), col("pa", "Points Against", "int"),
         col("ff", "Forfeits Removed", "int")],
        rows,
        [view("Most points per game", "ppg", "desc", highlight="ppg"),
         view("Fewest allowed per game", "oppg", "asc", highlight="oppg"),
         view("Best differential", "mov", "desc", highlight="mov"),
         view("Fewest points per game", "ppg", "asc", highlight="ppg"),
         view("Most allowed per game", "oppg", "desc", highlight="oppg"),
         view("Worst differential", "mov", "asc", highlight="mov")],
        extra={"class_key": "c", "source": "MSHSAA Season Records", "skipped": skipped})


# ---------------------------------------------------------------------------
# history-based sections
# ---------------------------------------------------------------------------

def load_history_games():
    """[(season, date, team_a, score_a, team_b, score_b)] for 2012-2025."""
    out = []
    for y in HISTORY_YEARS:
        repo = f"{SPORT_REPO_PREFIX}_{y}-{y + 1}"
        try:
            text = fetch(repo, f"{SPORT}_scoreboard_{y}.csv", as_json=False)
        except Exception as e:
            print(f"  WARNING: {repo} scoreboard unavailable ({e})")
            continue
        seen = set()
        for r in csv.DictReader(io.StringIO(text)):
            try:
                a, b = r["Home Team"].strip(), r["Away Team"].strip()
                sa, sb = int(r["Home Score"]), int(r["Away Score"])
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
            if sa == sb:
                continue
            k = (r["Date"], frozenset((a, b)))
            if k in seen:
                continue
            seen.add(k)
            out.append((y, r["Date"], a, sa, b, sb))
    return out


def sec_best_start(S, res, hist):
    by_team_season = defaultdict(lambda: defaultdict(list))
    for y, d, a, sa, b, sb in hist:
        by_team_season[a][y].append((d, sa > sb))
        by_team_season[b][y].append((d, sb > sa))
    rows = []
    for name in S["rated"]:
        games = res.get(name, [])
        n = len(games)
        if n < MIN_GAMES["best_start"]:
            continue
        w = sum(1 for x in games if x["won"])
        if w / n < 0.6:
            continue
        seasons = by_team_season.get(name, {})
        if len(seasons) < 5:
            continue
        better = []
        compared = 0
        for y, lst in seasons.items():
            lst.sort()
            if len(lst) < n:
                continue
            compared += 1
            wy = sum(1 for _, won in lst[:n] if won)
            if wy >= w:
                better.append((y, wy))
        if compared < 5:
            continue
        first = min(seasons)
        if not better:
            note = f"Best start in program history (since {season_label(first)})"
            since = SEASON - first
        else:
            y, wy = max(better)
            since = SEASON - y
            if since < 5:
                continue
            if wy == w:
                note = f"Best start since {season_label(y)} (also {wy}-{n - wy} then)"
            else:
                note = f"Best start since {season_label(y)} ({wy}-{n - wy} through {n} games)"
        rows.append({"t": name, "rec": record_str(w, n - w), "g": n, "note": note,
                     "yrs": since, "pb": 1 if not better else 0, "k": since * 100 + w})
    return section(
        "best_start", "History", "Best Starts in Years",
        "Teams whose record through their first N games is their best through N games in at least five "
        "seasons, checked against every season on file back to 2012-13.",
        [col("t", "Team", "team"), col("rec", "Record", "text"), col("note", "Note", "text"),
         col("yrs", "Seasons", "int")],
        rows,
        [view("Best starts", "k", "desc", highlight="note"),
         view("Program-best starts", "k", "desc", where={"key": "pb", "eq": 1}, highlight="note")])


def sec_droughts(S, res, hist, rem, today):
    meetings = defaultdict(list)
    for y, d, a, sa, b, sb in hist:
        meetings[frozenset((a, b))].append((d, a if sa > sb else b, y))
    for name, games in res.items():
        for x in games:
            if x["forfeit"]:
                continue
            if name < x["opp"]:      # add each 2026 game once
                meetings[frozenset((name, x["opp"]))].append(
                    (x["date"], name if x["won"] else x["opp"], SEASON))
    rows = []
    seen = set()
    for name, games in rem.items():
        for g in games:
            pair = frozenset((name, g["opp"]))
            if pair in seen:
                continue
            nxt = min(x["date"] for x in games if x["opp"] == g["opp"])
            if g["date"] != nxt:
                continue
            seen.add(pair)
            if name not in S["rated"] and g["opp"] not in S["rated"]:
                continue
            ms = sorted(meetings.get(pair, []))
            if len(ms) < DROUGHT_MIN:
                continue
            holder = ms[-1][1]
            n = 0
            for _, wnr, _ in reversed(ms):
                if wnr != holder:
                    break
                n += 1
            if n < DROUGHT_MIN:
                continue
            other = g["opp"] if holder == name else name
            last_win = next((y for _, wnr, y in reversed(ms) if wnr == other), None)
            rows.append({"date": g["date"], "a": other, "b": holder, "n": n,
                         "since": f"Last won {season_label(last_win)}" if last_win
                         else f"Hasn't won since at least {season_label(ms[0][2])}",
                         "series": f"{sum(1 for _, wnr, _ in ms if wnr == holder)}-"
                                   f"{sum(1 for _, wnr, _ in ms if wnr == other)}",
                         "p": r3(win_prob(S, other, holder)),
                         "cls": sorted({c for c in (S['rated'].get(other, {}).get('classification'),
                                                    S['rated'].get(holder, {}).get('classification')) if c})})
    return section(
        "rivalry_droughts", "History", "Rivalry Droughts on the Schedule",
        f"Upcoming regular-season games where one team has lost {DROUGHT_MIN}+ straight meetings "
        "(every game on file since 2012-13, plus this season), and its chance to end the drought.",
        [col("date", "Date", "date"), col("a", "Team in the Drought", "team"), col("b", "Opponent", "team"),
         col("n", "Straight Losses", "int"), col("series", "Series (Opp-Team)", "text"),
         col("since", "Last Win", "text"), col("p", "Chance to End It", "pct")],
        rows,
        [view("Longest droughts", "n", "desc", highlight="n"),
         view("Best chance to end one", "p", "desc", highlight="p")],
        extra={"kind": "games"})


def sec_alltime(S, hist_ratings):
    allv = []
    by_class = defaultdict(list)
    for i, season in enumerate(hist_ratings.get("seasons", [])):
        for t in season.get("teams", []):
            v = t.get("ovr_rating")
            if v is None:
                continue
            allv.append(v)
            if t.get("classification"):
                by_class[t["classification"]].append(v)
    if not allv:
        return None
    rows = []
    top = sorted(S["rated"].values(), key=lambda t: -t["ovr_rating"])[:100]
    for t in top:
        v = t["ovr_rating"]
        c = t["classification"]
        rank = 1 + sum(1 for x in allv if x > v)
        crank = 1 + sum(1 for x in by_class.get(c, []) if x > v)
        rows.append({"t": t["school"], "ovr": r2(v), "at": rank, "atc": crank,
                     "pct": r3(1 - (rank - 1) / len(allv))})
    yrs = hist_ratings.get("years_covered", [2012, 2025])
    return section(
        "alltime", "History", "This Season vs. All-Time",
        f"Where this season's top teams' current OVR would rank among all {len(allv):,} final team-season "
        f"ratings from {season_label(yrs[0])} to {season_label(yrs[-1])}, statewide and in their class. "
        "Early-season ratings still lean on last season and will move.",
        [col("t", "Team", "team"), col("ovr", "OVR Now", "sign1"), col("at", "All-Time Rank", "rank"),
         col("atc", "All-Time Class Rank", "rank"), col("pct", "Percentile", "pct")],
        rows,
        [view("Highest rated", "ovr", "desc", highlight="at")])


def sec_scorigami(scori):
    club = scori.get("club") or []
    rows = [{"date": x.get("date"), "score": x.get("score"), "w": x.get("w"), "l": x.get("l")} for x in club]
    tot = scori.get("totals", {})
    return section(
        "scorigami", "History", "Scorigami: New Final Scores This Season",
        f"Final scores that had never happened in Missouri {SPORT.replace('_', ' ')} since "
        f"{scori.get('first_label', '2012-13')}: {tot.get('new_this_season', len(rows))} so far this season, "
        f"out of {tot.get('unique', '?'):,} different final scores ever. See the full Scorigami page for every score.",
        [col("date", "Date", "date"), col("score", "Score", "text"), col("w", "Winner", "team"),
         col("l", "Loser", "team")],
        rows,
        [view("Newest first", "date", "desc"), view("Highest-scoring", "score", "desc")],
        extra={"kind": "games", "link": {"href": "/scorigami/", "label": "Full Scorigami page"}})


# ---------------------------------------------------------------------------
# district tournament odds
# ---------------------------------------------------------------------------

def bracket_order(size):
    """Standard seed order for a single-elimination bracket of `size` (power of 2)."""
    order = [1]
    while len(order) < size:
        n = len(order) * 2
        order = [x for s in order for x in (s, n + 1 - s)]
    return order


def district_title_odds(S, members):
    """Exact probabilities (no simulation) for a bracket seeded by strength.
    Returns {team: (p_final, p_title)}."""
    teams = sorted(members, key=lambda n: -S["strength"].get(n, S["fallback"]))
    size = 1
    while size < len(teams):
        size *= 2
    seeds = {i + 1: t for i, t in enumerate(teams)}
    slots = [seeds.get(s) for s in bracket_order(size)]     # None = bye
    # each slot: {team: prob of being here}
    cur = [({t: 1.0} if t else {}) for t in slots]
    rounds = int(math.log2(size))
    p_final = {}
    for rd in range(rounds):
        nxt = []
        for i in range(0, len(cur), 2):
            A, B = cur[i], cur[i + 1]
            out = defaultdict(float)
            if not A or not B:
                for t, p in (A or B).items():
                    out[t] += p
            else:
                for a, pa in A.items():
                    for b, pb in B.items():
                        q = win_prob(S, a, b)
                        out[a] += pa * pb * q
                        out[b] += pa * pb * (1 - q)
            nxt.append(dict(out))
        cur = nxt
        if rd == rounds - 2:
            for slot in cur:
                for t, p in slot.items():
                    p_final[t] = p
    title = cur[0] if cur else {}
    return {t: (p_final.get(t, 1.0 if rounds == 0 else 0.0), title.get(t, 0.0)) for t in teams}, teams


def sec_district_odds(S):
    groups = defaultdict(list)
    for t in S["classif"]:
        groups[(t["classification"], t["district"])].append(t["school"])
    team_rows, dist_rows = [], []
    for (c, d), members in groups.items():
        odds, order = district_title_odds(S, members)
        for seed, name in enumerate(order, 1):
            pf, pt = odds[name]
            team_rows.append({"t": name, "grp": f"Class {c} District {d}", "c": c, "seed": seed,
                              "n": len(order), "pf": r3(pf), "pt": r3(pt)})
        fav = order[0]
        live = sum(1 for n in order if odds[n][1] >= 0.10)
        dist_rows.append({"grp": f"Class {c} District {d}", "c": c, "fav": fav, "fp": r3(odds[fav][1]),
                          "sec": order[1] if len(order) > 1 else None,
                          "sp": r3(odds[order[1]][1]) if len(order) > 1 else None,
                          "live": live, "n": len(order)})
    note = ("Not an official seeding: the bracket is seeded by current OVR (coaches seed the real one), "
            "using today's ratings and the Matchup Preview win odds for every game.")
    s1 = section(
        "district_odds", "Postseason Outlook", "District Title Odds",
        "Each team's chance to reach its district final and win the district title. " + note,
        [col("t", "Team", "team"), col("pt", "Title Odds", "pct"), col("pf", "Reach Final", "pct"),
         col("grp", "District", "text"), col("seed", "Seed by OVR", "int"), col("n", "Teams", "int")],
        team_rows,
        [view("Biggest favorites", "pt", "desc", highlight="pt"),
         view("Best long shots (seed 3+)", "pt", "desc", where={"key": "seed", "gte": 3}, highlight="pt")],
        extra={"pct_cap": True})
    s2 = section(
        "open_districts", "Postseason Outlook", "Most Wide-Open Districts",
        "Districts ranked by how likely their favorite is to win it. \"Contenders\" counts teams "
        "with a 10%+ title chance. " + note,
        [col("grp", "District", "text"), col("fav", "Favorite", "team"), col("fp", "Favorite's Odds", "pct"),
         col("sec", "Top Challenger", "team"), col("sp", "Challenger's Odds", "pct"),
         col("live", "Contenders", "int"), col("n", "Teams", "int")],
        dist_rows,
        [view("Most wide-open", "fp", "asc", highlight="fp"), view("Most lopsided", "fp", "desc", highlight="fp")],
        extra={"class_key": "c", "pct_cap": True})
    return [s1, s2]


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main():
    S = load_season()
    today = datetime.datetime.now(CENTRAL).date().isoformat()
    res = team_results(S)
    rem = remaining_games(S, today)
    recaps = load_recaps()

    sections = []

    def add(fn, *args):
        try:
            out = fn(*args)
        except Exception as e:      # one bad section shouldn't sink the page
            print(f"  WARNING: {fn.__name__} failed: {e!r}")
            return
        if out is None:
            return
        for s in (out if isinstance(out, list) else [out]):
            sections.append(s)
            print(f"  {s['id']:<18} {len(s['rows']):>5} rows")

    print("Building sections...")
    add(sec_remaining, S, res, rem)
    add(sec_win_out, S, res, rem)
    add(sec_intriguing, S, today)
    add(sec_performance, S, recaps)
    try:
        add(sec_scoring, S, fetch("All_MO_Sports-Data", SEASON_RECORDS_PATH), res)
    except Exception as e:
        print(f"  WARNING: MSHSAA season records unavailable ({e})")
    add(sec_luck, S, res)
    add(sec_close, S, res)
    add(sec_best_losses, S, res)
    add(sec_sos_played, S, res)
    add(sec_quality_wins, S, res)
    add(sec_giant_killers, S, res)
    add(sec_district_strength, S)
    add(sec_movers, S)
    add(sec_streaks, S, res)
    add(sec_consistency, S)
    add(sec_upsets, S, recaps)

    print("Loading 2012-2025 games...")
    hist = load_history_games()
    print(f"  {len(hist)} historical games")
    if hist:
        add(sec_best_start, S, res, hist)
        add(sec_droughts, S, res, hist, rem, today)
    try:
        add(sec_alltime, S, fetch("All_MO_Sports-Data", RATINGS_HISTORY_PATH))
    except Exception as e:
        print(f"  WARNING: ratings history unavailable ({e})")
    try:
        add(sec_scorigami, fetch("All_MO_Sports-Data", SCORIGAMI_PATH))
    except Exception as e:
        print(f"  WARNING: scorigami file unavailable ({e})")
    add(sec_district_odds, S)

    # Team dictionary: every team referenced by any row
    names = set()
    for s in sections:
        team_keys = [c["k"] for c in s["columns"] if c["f"] == "team"]
        for r in s["rows"]:
            for k in team_keys:
                if r.get(k):
                    names.add(r[k])
    teams = {n: team_info(S, n) for n in sorted(names)}

    out = {
        "season": SEASON, "sport": SPORT, "sport_label": mp.SPORT_LABEL,
        "generated": datetime.datetime.now(CENTRAL).strftime("%B %-d, %Y at %-I:%M %p CT"),
        "ratings_updated": S["doc"].get("last_updated"),
        "through_date": max((x["date"] for v in res.values() for x in v), default=None),
        "teams": teams,
        "sections": sections,
    }
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Wrote {OUTPUT_PATH}: {len(sections)} sections, {len(teams)} teams, "
          f"{os.path.getsize(OUTPUT_PATH) / 1024:.0f} KB")


if __name__ == "__main__":
    main()
