"""
build_big_matchups_2026.py
==========================
Builds tonight's "Big Matchups Tonight" graphic (boys + girls, 1200x1500)
and emails it. Runs at the end of the Girls Basketball nightly workflow.

A game is a Big Matchup when BOTH teams are Top 20 in their own class, or
BOTH teams are Top 50 statewide. Class rank = order by OVR within the class.
Teams not in the ratings (out-of-state, non-MSHSAA) are skipped.

Inputs
  girls: girls_basketball_ratings_2026.json + girls_basketball_schedule_2026.json (this repo)
         + matchup_previews_girls_basketball_2026.json (scores and win %, optional)
  boys:  same three files from AllMOSports/Boys_Basketball_Ratings_2026-2027 (GitHub raw),
         or a local folder with --boys-dir
  logos: AllMOSports/All_MO_Sports-Data/logos_main2 (GitHub raw)
  fonts: fonts/BigShoulders-Bold.ttf, fonts/DejaVuSans.ttf, fonts/DejaVuSans-Bold.ttf

Output
  graphics/big_matchups_<yyyy-mm-dd>.png

Usage
  python build_big_matchups_2026.py                 # tonight (Central time), no email
  python build_big_matchups_2026.py --email         # needs GMAIL_USER, GMAIL_APP_PASSWORD (REPORT_TO optional)
  python build_big_matchups_2026.py --date 2026-12-08 --boys-dir ../boys
"""
import argparse
import io
import json
import math
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

from PIL import Image, ImageChops, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
SEASON = 2026
RAW = 'https://raw.githubusercontent.com/AllMOSports/{repo}/main/{path}'
BOYS_REPO = f'Boys_Basketball_Ratings_{SEASON}-{SEASON + 1}'
DATA_REPO = 'All_MO_Sports-Data'
BRAND_LOGO = 'logos_main2/ALL MO SPORTS LOGO - NEW.png'

CLASS_TOP = 20      # both teams top N in their class ...
STATE_TOP = 50      # ... or both teams top N statewide

# ---------------------------------------------------------------- data
def fetch(repo, path, binary=False):
    url = RAW.format(repo=repo, path=urllib.parse.quote(path))
    with urllib.request.urlopen(url, timeout=90) as r:
        data = r.read()
    return data if binary else json.loads(data.decode('utf-8-sig'))


def load_sport(prefix, local_dir=None, repo=None):
    names = (f'{prefix}_ratings_{SEASON}.json', f'{prefix}_schedule_{SEASON}.json')
    if local_dir:
        return [json.load(open(os.path.join(local_dir, n), encoding='utf-8')) for n in names]
    return [fetch(repo, n) for n in names]


def load_previews(prefix, local_dir=None, repo=None):
    """Matchup previews file (same projections as the preview pages).
    Optional: returns {} if it can't be loaded."""
    name = f'matchup_previews_{prefix}_{SEASON}.json'
    try:
        if local_dir:
            with open(os.path.join(local_dir, name), encoding='utf-8') as fh:
                data = json.load(fh)
        else:
            data = fetch(repo, name)
    except Exception as e:
        print(f'  (previews not loaded for {prefix}: {e})')
        return {}
    out = {}
    for x in data.get('games', []):
        pr = x.get('projection') or {}
        if pr.get('score') and pr.get('win_prob') and len(x.get('teams') or []) == 2:
            out[(x.get('date'), frozenset(x['teams']))] = x
    return out


WIN_PROB_SCALE = 7.05   # logistic scale that matches the previews' win %


def pick(L, R, prev, date):
    """(favorite, underdog, favorite win prob). Scores and win % come from
    the matchup previews file so the graphic matches the preview pages;
    if the game isn't there, fall back to the schedule projection."""
    x = prev.get((date, frozenset((L['n'], R['n']))))
    if x:
        sc = dict(zip(x['teams'], x['projection']['score']))
        wp = dict(zip(x['teams'], x['projection']['win_prob']))
        if L['n'] in sc and R['n'] in sc:
            L, R = dict(L, p=int(sc[L['n']])), dict(R, p=int(sc[R['n']]))
            if L['p'] == R['p']:           # basketball can't end tied
                if wp[L['n']] >= wp[R['n']]:
                    L['p'] += 1
                else:
                    R['p'] += 1
            win, lose = (L, R) if wp[L['n']] >= wp[R['n']] else (R, L)
            return win, lose, max(wp[L['n']], wp[R['n']])
    win, lose = (L, R) if L['p'] >= R['p'] else (R, L)
    return win, lose, 1 / (1 + math.exp(-(win['p'] - lose['p']) / WIN_PROB_SCALE))


def no_tie(a_score, b_score, a_ovr, b_ovr):
    """Round both projected scores to whole points; basketball can't end
    tied, so if they round to the same number the projected winner gets
    one more point. The winner is the team with the higher unrounded
    projection, or the higher OVR rating if those are exactly equal."""
    a, b = int(round(a_score)), int(round(b_score))
    if a == b:
        a_wins = a_score > b_score
        if a_score == b_score:
            a_wins = (a_ovr or 0) >= (b_ovr or 0)
        if a_wins:
            a += 1
        else:
            b += 1
    return a, b


def big_games(ratings, schedule, date):
    teams = {t['school']: t for t in ratings['teams']}
    by_class = {}
    for t in sorted(ratings['teams'], key=lambda t: t['ovr_rank']):
        by_class.setdefault(t['classification'], []).append(t['school'])
    crank = {s: i + 1 for lst in by_class.values() for i, s in enumerate(lst)}
    seen, out, skipped = set(), [], 0
    for team, games in schedule['teams'].items():
        for g in games:
            if g.get('date') != date or g.get('forfeit'):
                continue
            a, b = team, g.get('opponent')
            if not b:
                continue
            key = frozenset((a, b))
            if key in seen:
                continue
            seen.add(key)
            if a not in teams or b not in teams:
                skipped += 1
                continue
            if g.get('predicted_team_score') is None or g.get('predicted_opp_score') is None:
                continue
            ta, tb = teams[a], teams[b]
            in_class = crank[a] <= CLASS_TOP and crank[b] <= CLASS_TOP
            in_state = ta['ovr_rank'] <= STATE_TOP and tb['ovr_rank'] <= STATE_TOP
            if not (in_class or in_state):
                continue
            pa, pb = no_tie(g['predicted_team_score'], g['predicted_opp_score'],
                            ta.get('ovr_rating'), tb.get('ovr_rating'))
            L = dict(n=a, r=ta['ovr_rank'], c=crank[a], cl=ta['classification'], p=pa)
            R = dict(n=b, r=tb['ovr_rank'], c=crank[b], cl=tb['classification'], p=pb)
            if R['r'] < L['r']:          # better state rank on the left
                L, R = R, L
            out.append((L, R))
    out.sort(key=lambda lr: lr[0]['r'] + lr[1]['r'])
    return out, len(seen), skipped


# ---------------------------------------------------------------- drawing
S = 2   # render at 2x
NAVY = (16, 30, 58); GOLD = (235, 172, 48); GOLDT = (200, 140, 20)
GREY = (107, 118, 140); BAND = (235, 238, 246); LGREY = (222, 226, 236); WHITE = (255, 255, 255)
FONT_DIR = os.path.join(HERE, 'fonts')
SYS_DEJAVU = '/usr/share/fonts/truetype/dejavu'


def font_path(name):
    for d in (FONT_DIR, SYS_DEJAVU):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    raise FileNotFoundError(f'{name} not found in fonts/ (add it to the repo)')


BS, DJ, DR = (font_path(n) for n in ('BigShoulders-Bold.ttf', 'DejaVuSans-Bold.ttf', 'DejaVuSans.ttf'))
_fonts = {}


def F(path, size):
    k = (path, round(size * S))
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(path, k[1])
    return _fonts[k]


def slug(n):
    s = n.lower().replace("'", '').replace('.', '')
    s = re.sub(r'[()]', '', s)
    return re.sub(r'[^a-z0-9]+', '-', s).strip('-')


_logo_cache = {}


def team_logo(name):
    if name not in _logo_cache:
        img = None
        for cand in (slug(name), slug(name.split(' with ')[0])):
            try:
                img = Image.open(io.BytesIO(fetch(DATA_REPO, f'logos_main2/{cand}.png', binary=True))).convert('RGBA')
                break
            except Exception:
                continue
        if img is None:
            print(f'  (no logo for {name})')
        _logo_cache[name] = img
    return _logo_cache[name]


def brand_logo():
    try:
        lg = Image.open(io.BytesIO(fetch(DATA_REPO, BRAND_LOGO, binary=True))).convert('RGBA')
    except Exception as e:
        print(f'  (brand logo not loaded: {e})')
        return None
    # trim the white margin and make near-white transparent
    bg = Image.new('RGBA', lg.size, (255, 255, 255, 255))
    diff = ImageChops.difference(lg, bg).convert('L').point(lambda v: 255 if v > 25 else 0)
    alpha = ImageChops.multiply(lg.getchannel('A'), diff.point(lambda v: 255 if v else 0))
    box = alpha.getbbox()
    if box:
        lg = lg.crop(box)
    px = lg.load()
    for y in range(lg.height):
        for x in range(lg.width):
            r, g, b, a = px[x, y]
            if min(r, g, b) > 235:
                px[x, y] = (r, g, b, 0)
    return lg


def nice_date(date):
    d = datetime.strptime(date, '%Y-%m-%d')
    return f"{d.strftime('%A').upper()}, {d.strftime('%B').upper()} {d.day}, {d.year}"


SHORT = {'Westminster Christian Academy': 'Westminster Christian',
         'Liberty (Mountain View)': 'Liberty (Mtn. View)'}


def short(n):
    return SHORT.get(n, n)


def draw_graphic(sections, date, out_path):
    """sections: [(label, [(favorite, underdog, win_prob), ...]), ...]
    One line per game: '#7 Favorite over #20 Underdog | Projected | Win %'.
    1200x1500 (4:5); grows taller only on very busy nights."""
    W, M = 1200, 40
    n = sum(len(g) for _, g in sections)
    nsec = sum(1 for _, g in sections if g)
    TOP, SECH, FOOT = 244, 50, 100
    H = 1500
    rh = min(70, (H - FOOT - TOP - nsec * SECH) / max(n, 1))
    if rh < 52:                                   # busy night: keep rows readable
        rh = 52
        H = int(TOP + nsec * SECH + n * rh + FOOT)
    PX, WX = W - 190, W - 76                       # column centers: Projected, Win %

    im = Image.new('RGB', (W * S, H * S), WHITE)
    d = ImageDraw.Draw(im)
    s = lambda v: int(round(v * S))
    T = lambda x, y, t, f, c, a='la': d.text((s(x), s(y)), t, font=f, fill=c, anchor=a)
    tw = lambda t, f: d.textlength(t, font=f) / S

    def paste_logo(name, x, cy, size):
        l = team_logo(name)
        if l is None:
            return
        l = l.copy()
        l.thumbnail((s(size), s(size)), Image.LANCZOS)
        im.paste(l, (s(x) + (s(size) - l.width) // 2, s(cy) - l.height // 2), l)

    def rank_mark(x, cy, t, fav):
        T(x + 26, cy - 6, f"#{t['c']}", F(BS, 26), NAVY if fav else GREY, 'mm')
        T(x + 26, cy + 15, f"CLASS {t['cl']}", F(DJ, 9), GREY, 'mm')
        return 52

    # header
    d.rectangle([0, 0, s(W), s(10)], fill=GOLD)
    T(M, 60, '@All_MO_Sports', F(DJ, 18), GREY, 'lm')
    lg = brand_logo()
    if lg:
        lg.thumbnail((s(120), s(100)), Image.LANCZOS)
        im.paste(lg, (s(W - M) - lg.width, s(24)), lg)
    T(W / 2, 150, 'BIG MATCHUPS TONIGHT', F(BS, 84), NAVY, 'mm')
    T(W / 2, 205, f'{nice_date(date)}  •  OUR PICKS', F(DJ, 20), GOLDT, 'mm')

    y = TOP
    for label, games in sections:
        if not games:
            continue
        title = f'{label} BASKETBALL'
        T(M, y + 26, title, F(BS, 30), NAVY, 'lm')
        d.line([s(M + tw(title, F(BS, 30)) + 14), s(y + 27), s(PX - 70), s(y + 27)], fill=LGREY, width=s(2))
        T(PX, y + 27, 'PROJECTED', F(DJ, 13), GREY, 'mm')
        T(WX, y + 27, 'WIN %', F(DJ, 13), GREY, 'mm')
        y += SECH
        for i, (fav, dog, wp) in enumerate(games):
            cy = y + rh / 2
            if i % 2 == 0:
                d.rounded_rectangle([s(M), s(y + 2), s(W - M), s(y + rh - 2)], radius=s(8), fill=BAND)
            ls = rh - 18                           # logo size
            x = M + 10
            x += rank_mark(x, cy, fav, True) + 6
            paste_logo(fav['n'], x, cy, ls)
            x += ls + 10
            # one font size for both names: the largest that fits both
            fn, dn = short(fav['n']), short(dog['n'])
            fs = 32
            while fs > 16:
                f = F(BS, fs)
                if x + tw(fn, f) + 14 + 48 + 58 + ls + 10 + tw(dn, f) <= PX - 75:
                    break
                fs -= 1
            T(x, cy + 1, fn, f, NAVY, 'lm')
            x += tw(fn, f) + 14
            T(x, cy + 2, 'over', F(DR, 16), GREY, 'lm')
            x += 48
            x += rank_mark(x, cy, dog, False) + 6
            paste_logo(dog['n'], x, cy, ls)
            x += ls + 10
            T(x, cy + 1, dn, f, GREY, 'lm')
            T(PX, cy + 1, f"{fav['p']}–{dog['p']}", F(BS, 34), NAVY, 'mm')
            pct = round(wp * 100)
            T(WX, cy + 1, f'{pct}%', F(BS, 34), GOLDT if pct >= 60 else GREY, 'mm')
            y += rh

    # footer
    d.line([s(60), s(H - 78), s(W - 60), s(H - 78)], fill=GOLD, width=s(2))
    T(W / 2, H - 54, 'Projected scores from All MO Sports OFF and DEF Ratings  •  '
      f'Both teams top {CLASS_TOP} in class or top {STATE_TOP} statewide', F(DR, 14), GREY, 'mm')
    T(W / 2, H - 26, 'allmosports.com', F(DJ, 18), NAVY, 'mm')

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    im.save(out_path)
    print(f'graphic: {out_path} ({im.width}x{im.height})')
    return out_path


# ---------------------------------------------------------------- email
def send_email(subject, body, attachments=()):
    import smtplib
    from email.message import EmailMessage
    user = os.environ.get('GMAIL_USER')
    pw = os.environ.get('GMAIL_APP_PASSWORD')
    to = os.environ.get('REPORT_TO') or user
    if not user or not pw:
        print('(email not sent: GMAIL_USER / GMAIL_APP_PASSWORD not set)')
        print(subject); print(body)
        return
    msg = EmailMessage()
    msg['Subject'], msg['From'], msg['To'] = subject, f'All MO Sports <{user}>', to
    msg.set_content(body)
    for ap in attachments:
        with open(ap, 'rb') as f:
            msg.add_attachment(f.read(), maintype='image', subtype='png', filename=os.path.basename(ap))
    with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=60) as smtp:
        smtp.login(user, pw)
        smtp.send_message(msg)
    print(f'email sent to {to}')


def game_lines(games):
    return [f"   #{f['c']} {f['n']} (Class {f['cl']}) over #{u['c']} {u['n']} (Class {u['cl']})  ->  "
            f"{f['p']}-{u['p']}, {round(wp * 100)}% win"
            for f, u, wp in games]


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', help='YYYY-MM-DD (default: today in Central time)')
    ap.add_argument('--boys-dir', help='read boys files from this folder instead of GitHub')
    ap.add_argument('--email', action='store_true')
    a = ap.parse_args()
    date = a.date or datetime.now(ZoneInfo('America/Chicago')).strftime('%Y-%m-%d')

    sections, notes, failed = [], [], []
    for label, prefix, local, repo in (('BOYS', 'boys_basketball', a.boys_dir, BOYS_REPO),
                                       ('GIRLS', 'girls_basketball', HERE, None)):
        try:
            ratings, schedule = load_sport(prefix, local, repo)
            games, n, skipped = big_games(ratings, schedule, date)
            prev = load_previews(prefix, local, repo)
            games = [pick(L, R, prev, date) for L, R in games]
            sections.append((label, games))
            notes.append(f'{label.title()}: {len(games)} big matchups out of {n} games '
                         f'({skipped} skipped, unrated opponent). Ratings updated {ratings.get("last_updated", "?")}.')
        except Exception as e:
            failed.append(label.title())
            sections.append((label, []))
            notes.append(f'!! {label.title()} data failed to load: {e}')
    for n in notes:
        print(n)

    total = sum(len(g) for _, g in sections)
    pretty = nice_date(date).title()
    attachments = []
    if total:
        path = os.path.join(HERE, 'graphics', f'big_matchups_{date}.png')
        attachments.append(draw_graphic(sections, date, path))
        subject = f'All MO Sports Big Matchups: {total} game{"s" if total != 1 else ""} tonight ({pretty})'
    else:
        subject = f'All MO Sports Big Matchups: no big games tonight ({pretty})'

    if a.email:
        body = [f'Basketball Big Matchups Predictions for {pretty}', '']
        for label, games in sections:
            if games:
                body.append(f'{label.title()} ({len(games)}):')
                body += game_lines(games)
                body.append('')
        body += notes
        if failed:
            subject += ' (with errors)'
        try:
            send_email(subject, '\n'.join(body), attachments)
        except Exception as e:
            print(f'!! email failed: {e}')
            failed.append('email')
    if failed:
        sys.exit(1)


if __name__ == '__main__':
    main()
