"""
build_big_matchups_2026.py
==========================
Builds tonight's "Basketball Big Matchups Predictions" graphic (boys + girls)
and emails it. Runs at the end of the Girls Basketball nightly workflow.

A game is a Big Matchup when BOTH teams are Top 20 in their own class, or
BOTH teams are Top 50 statewide. Class rank = order by OVR within the class.
Teams not in the ratings (out-of-state, non-MSHSAA) are skipped.

Inputs
  girls: girls_basketball_ratings_2026.json + girls_basketball_schedule_2026.json (this repo)
  boys:  same two files from AllMOSports/Boys_Basketball_Ratings_2026-2027 (GitHub raw),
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
TWO_COL_AT = 13     # switch to two columns at this many games (like football)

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


def draw_graphic(sections, date, out_path):
    total = sum(len(g) for _, g in sections)
    cols = 2 if total >= TWO_COL_AT else 1
    CW, GAP, M = 1140, 40, 50          # card width, column gap, side margin
    W = M * 2 + cols * CW + (cols - 1) * GAP
    ROW, SEC, TOP = 128, 64, 300
    rows_h = sum(SEC + math.ceil(len(g) / cols) * ROW for _, g in sections if g)
    H = TOP + rows_h + 170

    im = Image.new('RGB', (W * S, H * S), WHITE)
    d = ImageDraw.Draw(im)
    s = lambda v: int(round(v * S))
    T = lambda x, y, t, f, c, a='la': d.text((s(x), s(y)), t, font=f, fill=c, anchor=a)
    tw = lambda t, f: d.textlength(t, font=f) / S

    # header
    d.rectangle([0, 0, s(W), s(10)], fill=GOLD)
    T(M, 72, '@All_MO_Sports', F(DJ, 20), GREY, 'lm')
    lg = brand_logo()
    if lg:
        lg.thumbnail((s(150), s(130)), Image.LANCZOS)
        im.paste(lg, (s(W - M) - lg.width, s(28)), lg)
    title = 'BASKETBALL BIG MATCHUPS PREDICTIONS'
    fs = 88
    while tw(title, F(BS, fs)) > W - 380:
        fs -= 2
    T(W / 2, 190, title, F(BS, fs), NAVY, 'mm')
    T(W / 2, 248, f'{nice_date(date)}  •  BOYS & GIRLS', F(DJ, 21), GOLDT, 'mm')
    d.line([s(M), s(282), s(W - M), s(282)], fill=GOLD, width=s(3))

    def paste_logo(name, x, cy, size=70):
        l = team_logo(name)
        if l is None:
            return
        l = l.copy()
        l.thumbnail((s(size), s(size)), Image.LANCZOS)
        im.paste(l, (s(x) + (s(size) - l.width) // 2, s(cy) - l.height // 2), l)

    def card(x0, y, i, L, R):
        if i % 2 == 0:
            d.rounded_rectangle([s(x0), s(y), s(x0 + CW), s(y + ROW - 10)], radius=s(10), fill=BAND)
        cy = y + (ROW - 10) / 2
        mid = x0 + CW / 2
        lw = L['p'] >= R['p']
        for side, t, win in (('L', L, lw), ('R', R, not lw)):
            meta = f"Class {t['cl']}  •  #{t['c']} in Class  •  #{t['r']} State"
            if side == 'L':
                paste_logo(t['n'], x0 + 16, cy); tx = x0 + 102; a = 'l'; sx = mid - 40; sa = 'r'
                maxw = mid - 40 - 70 - tx
            else:
                paste_logo(t['n'], x0 + CW - 86, cy); tx = x0 + CW - 102; a = 'r'; sx = mid + 40; sa = 'l'
                maxw = tx - (mid + 40 + 70)
            fs = 34
            while tw(t['n'], F(BS, fs)) > maxw and fs > 22:
                fs -= 1
            ms = 19
            while tw(meta, F(DJ, ms)) > maxw and ms > 14:
                ms -= 0.5
            T(tx, cy - 10, t['n'], F(BS, fs), NAVY if win else GREY, a + 's')
            T(tx, cy + 24, meta, F(DJ, ms), GREY, a + 's')
            T(sx, cy + 4, str(round(t['p'])), F(DJ, 32), GOLDT if win else GREY, sa + 'm')
        T(mid, cy + 2, 'VS', F(BS, 26), GREY, 'mm')

    y = TOP
    for name, games in sections:
        if not games:
            continue
        T(M, y + 34, f'{name} BASKETBALL', F(BS, 34), NAVY, 'lm')
        w = tw(f'{name} BASKETBALL', F(BS, 34))
        d.line([s(M + w + 18), s(y + 35), s(W - M), s(y + 35)], fill=LGREY, width=s(2))
        y += SEC
        per_col = math.ceil(len(games) / cols)
        for i, (L, R) in enumerate(games):
            c, r = divmod(i, per_col)
            card(M + c * (CW + GAP), y + r * ROW, r, L, R)
        y += per_col * ROW

    y += 10
    d.line([s(80), s(y), s(W - 80), s(y)], fill=GOLD, width=s(2))
    T(W / 2, y + 32, f'Games included: both teams ranked in the top {CLASS_TOP} of their class '
                     f'or in the top {STATE_TOP} statewide', F(DR, 15), GREY, 'mm')
    T(W / 2, y + 58, 'Games shown are predictions only, based on All MO Sports OFF and DEF Ratings',
      F(DR, 15), GREY, 'mm')
    T(W / 2, y + 100, 'allmosports.com', F(DJ, 20), GREY, 'mm')

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    im.save(out_path, optimize=True)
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
    out = []
    for L, R in games:
        w, l = (L, R) if L['p'] >= R['p'] else (R, L)
        out.append(f"   #{L['r']} {L['n']} vs #{R['r']} {R['n']}  ->  "
                   f"{w['n']} {round(w['p'])}-{round(l['p'])}")
    return out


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
