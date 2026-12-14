"""
Daily data check for the 2026-27 basketball games (boys or girls).

Runs right after the ratings step and looks for games that are probably
wrong -- the same kinds of problems found by hand in December:

  1. DUPLICATES    same team, same day, same score listed twice
                   (usually once under an out-of-state-looking name)
  2. TWO GAMES     a team with 2+ games against Missouri teams on one day
     ONE DAY       (JV games, the wrong same-named school, a wrong date)
  3. WAY OFF       a team the ratings favored by 20+ that lost, or won by
     PROJECTION    5 or fewer (JV games, wrong school, score typos)
  4. ODD SCORES    a near-shutout or a very high score (likely a typo)
  5. RECORD VS     MSHSAA's season-records page shows 2+ more games for a
     MSHSAA        team than we have (games our scrape missed), skipping
                   teams you've already corrected
  6. MISSING       games between two rated Missouri teams, 3+ days old,
     SCORES        still without a score (they're missing from the ratings)
  (also lists new 1-0 forfeits, which are kept off the ratings)

Each item is reported once. Anything already reported is saved in
audit_seen_<sport>_2026.json, so tomorrow's email only shows what's new
(plus a count of older items). Run with --all to list everything again.

For each suspect game the report prints the line to paste into
<sport>_manual_name_overrides.json if you decide to remove it.

Usage:
  python audit_games_2026.py --sport boys_basketball            # report only
  python audit_games_2026.py --sport girls_basketball --email    # + email
  python audit_games_2026.py --sport boys_basketball --all       # list everything

Email uses the GMAIL_USER / GMAIL_APP_PASSWORD (and optional REPORT_TO)
repo secrets, the same as the Big Matchups and weekly graphics emails.
"""
import argparse
import json
import os
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

SEASON = 2026
FAV_MARGIN = 20        # a team the ratings favor by this many points...
FAV_CLOSE = 5          # ...that lost, or won by this many or fewer, is flagged
SCORE_LIMITS = {       # (flag a team scoring under, flag a team scoring over)
    "boys_basketball": (8, 120),
    "girls_basketball": (4, 100),
}
RECORD_GAP = 2         # MSHSAA lists this many more games than we have
MISSING_DAYS = 3       # a game this many days old with no score
MISSING_MAX = 25       # missing-score games listed (the rest are counted)
RECORDS_URL = ("https://raw.githubusercontent.com/AllMOSports/All_MO_Sports-Data/"
               "main/output/season_records/{sport}_season_records.json")
LABELS = {"boys_basketball": "Boys Basketball", "girls_basketball": "Girls Basketball"}


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def played(g):
    return g.get("score1") is not None and g.get("score2") is not None


def is_forfeit(g):
    # MSHSAA posts most forfeits as 1-0 (the ratings scripts treat them the same way)
    if g.get("forfeit"):
        return True
    return sorted((g["score1"], g["score2"])) == [0, 1]


def line(g):
    return f"{g['date']}  {g['team1']} {g['score1']}-{g['score2']} {g['team2']}"


def exclude_hint(g):
    return ('    remove: {"date": "%s", "team1": "%s", "team2": "%s"}'
            % (g["date"], g["team1"], g["team2"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sport", required=True, choices=sorted(LABELS))
    ap.add_argument("--email", action="store_true")
    ap.add_argument("--all", action="store_true", help="list everything, not just new items")
    args = ap.parse_args()
    sp = args.sport
    label = LABELS[sp]

    games = load(f"{sp}_games_{SEASON}_all.json", [])
    ratings = load(f"{sp}_ratings_{SEASON}.json", {})
    overrides = load(f"{sp}_manual_name_overrides.json", {}) or {}
    seen_path = f"audit_seen_{sp}_{SEASON}.json"
    seen = set(load(seen_path, []) or [])
    if not games:
        print(f"No {sp}_games_{SEASON}_all.json -- nothing to check.")
        return

    ovr = {t["school"]: t["ovr_rating"] for t in ratings.get("teams", [])}
    rated = set(ovr)
    today = datetime.now(ZoneInfo("America/Chicago")).date()

    # teams you've already hand-corrected (their records will differ from MSHSAA's)
    corrected = set()
    for e in overrides.get("exclusions", []):
        corrected.update([e.get("team1"), e.get("team2")])
    for c in overrides.get("corrections", []):
        corrected.add(c.get("known_team"))
    for c in overrides.get("date_corrections", []):
        corrected.update([c.get("team1"), c.get("team2")])

    sections = defaultdict(list)     # name -> [(key, text)]
    done = [g for g in games if played(g)]

    # ---- 1 + 2: duplicates and two games on one day ----
    by_team_day = defaultdict(list)
    for g in done:
        for side in (1, 2):
            if g[f"team{side}_classified"]:
                by_team_day[(g[f"team{side}"], g["date"])].append(g)
    for (team, d), gs in sorted(by_team_day.items(), key=lambda x: x[0][1]):
        if len(gs) < 2:
            continue
        scores = defaultdict(list)
        for g in gs:
            scores[tuple(sorted((g["score1"], g["score2"])))].append(g)
        dup_found = False
        for sc, same in scores.items():
            if len(same) > 1:
                dup_found = True
                # suggest removing the copy with an out-of-state-looking name
                extra = [g for g in same if not (g["team1_classified"] and g["team2_classified"])]
                extra = extra[0] if extra else same[-1]
                text = (f"{team} on {d}: same score listed twice\n"
                        + "".join(f"    {line(g)}\n" for g in same)
                        + exclude_hint(extra))
                sections["DUPLICATES"].append((f"dup|{team}|{d}|{sc}", text))
        if dup_found:
            continue
        mo_games = [g for g in gs if g["team1_classified"] and g["team2_classified"]]
        if not mo_games:
            continue          # an out-of-state tournament, two games is normal
        text = (f"{team} has {len(gs)} games on {d}:\n"
                + "".join(f"    {line(g)}\n" for g in gs)).rstrip()
        sections["TWO GAMES ONE DAY"].append((f"double|{team}|{d}", text))

    # ---- 3: way off the projection ----
    for g in done:
        if is_forfeit(g):
            continue
        a, b = g["team1"], g["team2"]
        if a not in rated or b not in rated:
            continue
        exp = ovr[a] - ovr[b]
        act = g["score1"] - g["score2"]
        # Only flag results that went the underdog's way: a favorite that
        # lost or barely won when it "should" have won big. Bigger blowouts
        # than expected are normal and not a sign of bad data.
        fav_margin = act if exp >= 0 else -act     # favorite's actual margin
        if abs(exp) >= FAV_MARGIN and fav_margin <= FAV_CLOSE:
            fav = a if exp >= 0 else b
            fav_res = "lost" if (act < 0) == (exp >= 0) else "won by only %d" % abs(act)
            text = (f"{line(g)}\n    ratings expected {fav} by {abs(exp):.0f}; {fav} {fav_res}\n"
                    + exclude_hint(g))
            sections["WAY OFF THE PROJECTION"].append(
                (f"miss|{g['date']}|{a}|{b}", text))

    # ---- 4: odd scores ----
    for g in done:
        if is_forfeit(g):
            continue
        lo, hi = min(g["score1"], g["score2"]), max(g["score1"], g["score2"])
        low_lim, high_lim = SCORE_LIMITS[sp]
        if lo < low_lim or hi > high_lim:
            sections["ODD SCORES"].append(
                (f"odd|{g['date']}|{g['team1']}|{g['team2']}",
                 f"{line(g)}\n    check the score on MSHSAA"))

    # ---- forfeits (info) ----
    for g in done:
        if is_forfeit(g):
            sections["FORFEITS (kept on records, left out of ratings)"].append(
                (f"ff|{g['date']}|{g['team1']}|{g['team2']}", line(g)))

    # ---- 5: record vs MSHSAA ----
    ours = defaultdict(lambda: [0, 0])
    for g in done:
        if g["score1"] == g["score2"]:
            continue
        for side, won in ((1, g["score1"] > g["score2"]), (2, g["score2"] > g["score1"])):
            if g[f"team{side}_classified"]:
                ours[g[f"team{side}"]][0 if won else 1] += 1
    try:
        rec = requests.get(RECORDS_URL.format(sport=sp), timeout=30).json()
        scraped = rec.get("scraped_at", "")
        for t in rec.get("teams", []):
            name = t.get("school")
            if name not in rated or name in corrected:
                continue
            w, l = ours[name]
            mw, ml = t.get("wins") or 0, t.get("losses") or 0
            # Only "MSHSAA has more": MSHSAA's records page often lags the
            # scoreboard, so "we have more" is usually just timing.
            if (mw + ml) - (w + l) >= RECORD_GAP:
                sections["RECORD VS MSHSAA"].append(
                    (f"rec|{name}|{w}-{l}|{mw}-{ml}",
                     f"{name}: ours {w}-{l}, MSHSAA {mw}-{ml} "
                     f"({(mw + ml) - (w + l)} game(s) on MSHSAA's record that aren't in our games)"))
        if scraped:
            print(f"MSHSAA records scraped {scraped}")
    except Exception as e:
        print(f"  (couldn't read MSHSAA season records: {e})")

    # ---- 6: missing scores ----
    cutoff = (today - timedelta(days=MISSING_DAYS)).isoformat()
    for g in games:
        if played(g) or g["date"] > cutoff:
            continue
        if g["team1"] not in rated or g["team2"] not in rated:
            continue
        sections["MISSING SCORES"].append(
            (f"miss_score|{g['date']}|{g['team1']}|{g['team2']}",
             f"{g['date']}  {g['team1']} vs {g['team2']}"))

    # ---- report: new items first ----
    order = ["DUPLICATES", "TWO GAMES ONE DAY", "WAY OFF THE PROJECTION", "ODD SCORES",
             "RECORD VS MSHSAA", "MISSING SCORES",
             "FORFEITS (kept on records, left out of ratings)"]
    new_total, old_total = 0, 0
    out = [f"{label} data check - {today.strftime('%a, %b')} {today.day}",
           f"Ratings updated {ratings.get('last_updated', '?')}", ""]
    for name in order:
        items = sections.get(name, [])
        new = [(k, t) for k, t in items if args.all or k not in seen]
        old = len(items) - len(new)
        new_total += len(new)
        old_total += old
        if not new:
            continue
        out.append(f"== {name} ({len(new)} new" + (f", {old} reported before)" if old else ")"))
        shown = new[:MISSING_MAX] if name == "MISSING SCORES" else new
        for _, t in shown:
            out.append(t)
            out.append("")
        if len(shown) < len(new):
            out.append(f"...and {len(new) - len(shown)} more (see {sp}_missing_scores_{SEASON}.csv)")
            out.append("")
    if new_total == 0:
        out.append("Nothing new to check today.")
    out.append("")
    out.append(f"{old_total} item(s) reported on earlier days aren't repeated "
               f"(run with --all to see everything).")
    out.append("To remove a game, add its 'remove' line to the exclusions list in "
               f"{sp}_manual_name_overrides.json.")
    report = "\n".join(out)
    print(report)

    with open(f"audit_report_{sp}_{SEASON}.txt", "w", encoding="utf-8") as f:
        f.write(report + "\n")
    for items in sections.values():
        seen.update(k for k, _ in items)
    with open(seen_path, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, indent=0)

    if args.email:
        subject = (f"{label} data check: {new_total} new item(s)" if new_total
                   else f"{label} data check: all clear")
        send_email(subject, report)


def send_email(subject, body):
    import smtplib
    from email.message import EmailMessage
    user = os.environ.get("GMAIL_USER")
    pw = os.environ.get("GMAIL_APP_PASSWORD")
    to = os.environ.get("REPORT_TO") or user
    if not user or not pw:
        print("(email not sent: GMAIL_USER / GMAIL_APP_PASSWORD not set)")
        return
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, f"All MO Sports <{user}>", to
    msg.set_content(body)
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as smtp:
            smtp.login(user, pw)
            smtp.send_message(msg)
        print(f"Emailed the report to {to}")
    except Exception as e:
        print(f"  WARNING: email failed: {e}")


if __name__ == "__main__":
    main()
