"""
Girls Basketball 2026-27 -- Rankings graphics (All MO Sports)

Builds Top-10 rankings PNGs from the nightly ratings output:
  graphics/girls_basketball_all_classes_2026.png      (statewide)
  graphics/girls_basketball_class_<N>_2026.png        (one per class)

Superscript ranks (1st, 2nd, ...) are ranks WITHIN that graphic's scope:
statewide on the all-classes graphic, within the class on class graphics.

Repo files it uses:
  girls_basketball_ratings_2026.json    ratings output (required)
  classifications.json             only if the ratings JSON has no class field
  girls_basketball_games_2026.json      to find the "through <date>" games date
  allmosports_logo.png             top-right brand logo
  fonts/BigShouldersDisplay-800.ttf, fonts/BigShouldersDisplay-700.ttf,
  fonts/DejaVuSans-Bold.ttf        (downloaded automatically if missing)
  logos/<slug>.png                 optional local team logos (checked first)

Weekly Rankings Update graphics:
  python <this script> --weekly
  Same graphics, plus an arrow under each OVR rating showing the change
  since last week's release (prev_week_rank / prev_week_class_rank, written
  by build_daily_rank_changes_2026.py). Saved to graphics/weekly/ so the
  nightly graphics in graphics/ are untouched. The workflow runs this
  automatically on release-day runs.

  python <this script> --weekly --email
  Same, then emails all of the weekly graphics in one message, using the
  GMAIL_USER / GMAIL_APP_PASSWORD (and optional REPORT_TO) repo secrets.

Optional environment overrides:
  THROUGH_DATE=2026-12-15   force the subtitle date
  TOP_N=10                  number of teams per graphic
"""

import json
import os
import re
import sys
from datetime import datetime, timedelta, date
from io import BytesIO
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw, ImageFont

# ----------------------------------------------------------------------------
# CONFIG
# ----------------------------------------------------------------------------
SPORT_TITLE   = "GIRLS BASKETBALL"
SEASON        = 2026          # file names (season label = start year)
SEASON_LABEL  = "2026-27"     # what prints in the statewide title
RATINGS_FILE  = "girls_basketball_ratings_2026.json"
GAMES_FILE    = "girls_basketball_games_2026.json"
CLASS_FILE    = "classifications.json"
CLASS_SPORT_KEYS = ["girls_basketball", "girls basketball", "Girls Basketball", "basketball_girls", "gbb"]
BRAND_LOGO    = "allmosports_logo.png"   # local file in the repo (checked first)
# ...or a GitHub raw link to the logo, used when the local file isn't there.
BRAND_LOGO_URL = ("https://raw.githubusercontent.com/AllMOSports/All_MO_Sports-Data/"
                  "main/logos_main2/ALL%20MO%20SPORTS%20LOGO%20-%20NEW.png")
OUT_DIR       = "graphics"
FILE_PREFIX   = "girls_basketball"
TOP_N         = int(os.environ.get("TOP_N", "10"))
NOTE_TEXT     = "ONLY GAMES AGAINST MSHSAA OPPONENTS ARE INCLUDED IN THESE RATINGS"
HANDLE        = "@All_MO_Sports"
SITE          = "allmosports.com"
EVENT_WORD    = "GAMES"
SHOW_OFF_DEF  = True      # False = OVR only, team name centered in the row
DECIMALS      = 1         # basketball ratings are in points (soccer used 2 for goals)

# Team logos: local folder first, then this URL ({slug} is filled in).
LOCAL_LOGO_DIR = "logos"
LOGO_URL = ("https://raw.githubusercontent.com/AllMOSports/All_MO_Sports-Data/"
            "main/logos_main2/{slug}.png")

# Field-name candidates in the ratings JSON (first match wins).
F_TEAM  = ["display_name", "team", "Team", "school", "School", "name", "Name"]
F_OFF   = ["off", "OFF", "off_rating", "offense", "Offense", "offensive_rating", "Off"]
F_DEF   = ["def", "DEF", "def_rating", "defense", "Defense", "defensive_rating", "Def"]
F_OVR   = ["ovr", "OVR", "overall", "Overall", "ovr_rating", "rating", "Rating", "overall_rating"]
F_CLASS = ["class", "Class", "classification", "Classification", "cls"]
F_SLUG  = ["slug", "Slug", "logo_slug"]

# Fonts (committed in fonts/ -- downloaded on first run if missing)
FONT_DIR = "fonts"
FONT_SOURCES = {
    "BigShouldersDisplay-800.ttf":
        "https://cdn.jsdelivr.net/npm/@fontsource/big-shoulders-display/files/"
        "big-shoulders-display-latin-800-normal.woff2",
    "BigShouldersDisplay-700.ttf":
        "https://cdn.jsdelivr.net/npm/@fontsource/big-shoulders-display/files/"
        "big-shoulders-display-latin-700-normal.woff2",
    "DejaVuSans-Bold.ttf":
        "https://cdn.jsdelivr.net/npm/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSans-Bold.ttf",
}

WEEKLY_DIR = os.path.join("graphics", "weekly")

# Colors
UP_GREEN  = (27, 122, 62)
DOWN_RED  = (180, 35, 24)
NAVY      = (16, 30, 58)      # #101E3A
GOLD      = (235, 172, 48)    # #EBAC30  bars, circles, rules
GOLD_TEXT = (201, 142, 29)    # darker gold for text
GRAY      = (107, 116, 136)
ROW_SHADE = (233, 237, 245)
WHITE     = (255, 255, 255)

# Layout (px) -- matched to the original 1160-wide graphic
W         = 1160
ROW_TOP0  = 426
ROW_PITCH = 118
ROW_H     = 109
ROW_X0, ROW_X1 = 50, 1110
OVR_RIGHT = 1087      # right edge of the OVR rating (lines up with the header)

# Left side of each row. Weekly graphics put the arrow at the far left,
# then the rank; nightly graphics have no arrow, so everything shifts left.
LAYOUT = {
    "weekly":  {"move_x": 84,   "rank_x": 148, "logo_x": 218, "name_x": 266, "name_max": 640},
    "nightly": {"move_x": None, "rank_x": 98,  "logo_x": 172, "name_x": 220, "name_max": 690},
}

# Rank number style:
#   "tile"  navy rounded square, white number
#   "plain" large navy number, no shape
#   "ring"  navy outline circle, navy number
RANK_STYLE = os.environ.get("RANK_STYLE", "tile")

# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def ordinal(n):
    n = int(n)
    if 10 <= n % 100 <= 20:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def pick(rec, keys, default=None):
    for k in keys:
        if k in rec and rec[k] not in (None, ""):
            return rec[k]
    return default


def norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def slugify(s):
    s = str(s).lower().replace("&", "and").replace("'", "").replace(".", "")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def class_num(v):
    if v is None:
        return None
    m = re.search(r"\d+", str(v))
    return int(m.group()) if m else None


def ensure_fonts():
    os.makedirs(FONT_DIR, exist_ok=True)
    for fname, url in FONT_SOURCES.items():
        path = os.path.join(FONT_DIR, fname)
        if os.path.exists(path):
            continue
        try:
            print(f"Downloading font {fname} ...")
            r = requests.get(url, timeout=30)
            r.raise_for_status()
            data = r.content
            if url.endswith((".woff2", ".woff")):
                from fontTools.ttLib import TTFont  # pip install fonttools brotli
                f = TTFont(BytesIO(data))
                f.flavor = None
                f.save(path)
            else:
                with open(path, "wb") as fh:
                    fh.write(data)
        except Exception as e:
            print(f"  WARNING: could not get {fname}: {e}")


def load_font(fname, size):
    for p in (os.path.join(FONT_DIR, fname),
              f"/usr/share/fonts/truetype/dejavu/{fname}"):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",):
        if os.path.exists(p):
            print(f"  WARNING: {fname} missing, using DejaVu Sans Bold")
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)


def head(size, weight=800):
    return load_font(f"BigShouldersDisplay-{weight}.ttf", size)


def body(size):
    return load_font("DejaVuSans-Bold.ttf", size)


def text_w(draw, text, font):
    return draw.textlength(text, font=font)


def draw_spaced(draw, x_center, y_baseline, text, font, fill, tracking):
    total = sum(text_w(draw, c, font) for c in text) + tracking * (len(text) - 1)
    x = x_center - total / 2
    for c in text:
        draw.text((x, y_baseline), c, font=font, fill=fill, anchor="ls")
        x += text_w(draw, c, font) + tracking


def paste_circle(img, cx, cy, r, color, scale=4):
    """Anti-aliased filled circle."""
    size = 2 * r
    big = Image.new("L", (size * scale, size * scale), 0)
    ImageDraw.Draw(big).ellipse((0, 0, size * scale - 1, size * scale - 1), fill=255)
    mask = big.resize((size, size), Image.LANCZOS)
    img.paste(Image.new("RGB", (size, size), color), (cx - r, cy - r), mask)


def paste_rounded_rect(img, cx, cy, w, h, radius, color, scale=4):
    """Anti-aliased filled rounded rectangle centered on (cx, cy)."""
    big = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * scale - 1, h * scale - 1),
                                          radius=radius * scale, fill=255)
    mask = big.resize((w, h), Image.LANCZOS)
    img.paste(Image.new("RGB", (w, h), color), (cx - w // 2, cy - h // 2), mask)


def paste_ring(img, cx, cy, r, width, color, scale=4):
    """Anti-aliased circle outline."""
    size = 2 * r
    big = Image.new("L", (size * scale, size * scale), 0)
    ImageDraw.Draw(big).ellipse((0, 0, size * scale - 1, size * scale - 1),
                                outline=255, width=width * scale)
    mask = big.resize((size, size), Image.LANCZOS)
    img.paste(Image.new("RGB", (size, size), color), (cx - r, cy - r), mask)


def draw_rank(img, d, cx, cy, n):
    if RANK_STYLE == "plain":
        d.text((cx, cy + 2), str(n), font=head(64), fill=NAVY, anchor="mm")
    elif RANK_STYLE == "ring":
        paste_ring(img, cx, cy, 32, 4, NAVY)
        d.text((cx, cy + 1), str(n), font=head(42), fill=NAVY, anchor="mm")
    else:  # tile
        paste_rounded_rect(img, cx, cy, 64, 64, 12, NAVY)
        d.text((cx, cy + 1), str(n), font=head(44), fill=WHITE, anchor="mm")


def trim_white(im, cutoff=245):
    """Make the near-white background transparent and crop to the logo,
    so a logo saved with a big white border still prints at full size."""
    im = im.convert("RGBA")
    px = [(0, 0, 0, 0) if (r >= cutoff and g >= cutoff and b >= cutoff) else (r, g, b, a)
          for (r, g, b, a) in im.getdata()]
    im.putdata(px)
    bbox = im.getbbox()
    return im.crop(bbox) if bbox else im


def load_brand_logo():
    im = None
    if os.path.exists(BRAND_LOGO):
        im = Image.open(BRAND_LOGO)
    elif BRAND_LOGO_URL:
        try:
            r = requests.get(BRAND_LOGO_URL, timeout=20)
            r.raise_for_status()
            im = Image.open(BytesIO(r.content))
        except Exception as e:
            print(f"  WARNING: couldn't download brand logo: {e}")
    return trim_white(im) if im is not None else None


def fit_image(im, box_w, box_h):
    im = im.convert("RGBA")
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    im.thumbnail((box_w, box_h), Image.LANCZOS)
    return im


_logo_cache = {}


def _fetch_logo(slug):
    """Look up one slug: local logos/ folder first, then LOGO_URL."""
    if slug in _logo_cache:
        return _logo_cache[slug]
    im = None
    for ext in ("png", "webp", "jpg"):
        p = os.path.join(LOCAL_LOGO_DIR, f"{slug}.{ext}")
        if os.path.exists(p):
            im = Image.open(p)
            break
    if im is None and LOGO_URL:
        try:
            r = requests.get(LOGO_URL.format(slug=slug), timeout=15)
            if r.status_code == 200:
                im = Image.open(BytesIO(r.content))
        except Exception:
            pass
    _logo_cache[slug] = im
    return im


def logo_candidates(team):
    """Slugs to try, in order. Co-op teams ("Host with Partner, Partner2")
    fall back to the host school's logo, since that's the file that exists."""
    names = [team["slug"], slugify(team["name"])]
    m = re.split(r"\s+with\s+", team["name"], maxsplit=1, flags=re.I)
    if len(m) == 2:
        host = m[0].strip()
        names += [slugify(host)]
    out = []
    for s in names:
        if s and s not in out:
            out.append(s)
    return out


def get_team_logo(team):
    tried = logo_candidates(team)
    for slug in tried:
        im = _fetch_logo(slug)
        if im is not None:
            return im
    print(f"  (no logo for '{team['name']}' -- tried: {', '.join(tried)})")
    return None


# ----------------------------------------------------------------------------
# Data loading
# ----------------------------------------------------------------------------
def load_ratings():
    with open(RATINGS_FILE, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        for k in ("teams", "ratings", "data", "rankings", "results"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
        else:
            # dict keyed by team name
            if all(isinstance(v, dict) for v in data.values()):
                data = [dict(v, team=v.get("team", k)) for k, v in data.items()]
    if not isinstance(data, list):
        sys.exit(f"Couldn't find a list of teams in {RATINGS_FILE}")

    teams = []
    for rec in data:
        name = pick(rec, F_TEAM)
        off, dfn, ovr = pick(rec, F_OFF), pick(rec, F_DEF), pick(rec, F_OVR)
        if name is None or off is None or dfn is None:
            continue
        off, dfn = float(off), float(dfn)
        ovr = float(ovr) if ovr is not None else off + dfn
        teams.append({
            "name": str(name),
            "off": off, "def": dfn, "ovr": ovr,
            "cls": class_num(pick(rec, F_CLASS)),
            "slug": pick(rec, F_SLUG) or slugify(name),
            # last week's ranks (absent until build_daily_rank_changes has a snapshot)
            "has_prev_week": "prev_week_rank" in rec,
            "prev_week": rec.get("prev_week_rank"),
            "prev_week_cls": rec.get("prev_week_class_rank"),
        })
    print(f"Loaded {len(teams)} teams from {RATINGS_FILE}")
    return teams


def load_class_map():
    """Return {normalized school name: class number} from classifications.json."""
    if not os.path.exists(CLASS_FILE):
        return {}
    with open(CLASS_FILE, encoding="utf-8") as fh:
        data = json.load(fh)
    out = {}

    def absorb(obj):
        if isinstance(obj, list):
            for rec in obj:
                if isinstance(rec, dict):
                    nm, cl = pick(rec, F_TEAM), pick(rec, F_CLASS)
                    if nm is not None and cl is not None:
                        out[norm(nm)] = class_num(cl)
        elif isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, list) and class_num(k):        # {"1": [schools]}
                    for nm in v:
                        if isinstance(nm, str):
                            out[norm(nm)] = class_num(k)
                        elif isinstance(nm, dict):
                            n2 = pick(nm, F_TEAM)
                            if n2:
                                out[norm(n2)] = class_num(k)
                elif isinstance(v, (int, str)) and class_num(v):  # {"school": 3}
                    out[norm(k)] = class_num(v)

    if isinstance(data, dict):
        for key in CLASS_SPORT_KEYS:
            if key in data:
                absorb(data[key])
                break
        else:
            absorb(data)
    else:
        absorb(data)
    return out


def find_through_date():
    env = os.environ.get("THROUGH_DATE")
    if env:
        return datetime.strptime(env, "%Y-%m-%d").date()
    today = datetime.now(ZoneInfo("America/Chicago")).date()
    best = None
    if os.path.exists(GAMES_FILE):
        try:
            with open(GAMES_FILE, encoding="utf-8") as fh:
                games = json.load(fh)
            if isinstance(games, dict):
                games = next((v for v in games.values() if isinstance(v, list)), [])
            for g in games:
                if not isinstance(g, dict):
                    continue
                raw = pick(g, ["date", "Date", "game_date", "match_date"])
                if not raw:
                    continue
                # The games file also lists upcoming (unscored) games -- only
                # completed ones count toward "through <date>".
                if g.get("score1") is None or g.get("score2") is None:
                    continue
                d = None
                for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y-%m-%dT%H:%M:%S"):
                    try:
                        d = datetime.strptime(str(raw)[:19], fmt).date()
                        break
                    except ValueError:
                        continue
                if d and d <= today and (best is None or d > best):
                    best = d
        except Exception as e:
            print(f"  WARNING: couldn't read {GAMES_FILE}: {e}")
    return best or (today - timedelta(days=1))


# ----------------------------------------------------------------------------
# Rendering
# ----------------------------------------------------------------------------
def load_prev_week_date():
    try:
        with open(RATINGS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and data.get("prev_week_date"):
            return datetime.strptime(data["prev_week_date"], "%Y-%m-%d").date()
    except Exception:
        pass
    return None


def draw_move(d, center_x, mid_y, prev, cur, font):
    """Centered "\u25B23" / "\u25BC3" / "\u2014" / "NEW" under the OVR rating."""
    if prev is None:
        text, color = "NEW", GOLD_TEXT
    else:
        diff = int(prev) - int(cur)
        if diff > 0:
            text, color = f"\u25B2{diff}", UP_GREEN
        elif diff < 0:
            text, color = f"\u25BC{-diff}", DOWN_RED
        else:
            text, color = "\u2014", GRAY
    d.text((center_x, mid_y), text, font=font, fill=color, anchor="mm")


def render(title, through, teams, out_path, brand_logo, move_key=None, move_since=None):
    """teams: full list for this scope (ranks computed across all of them).
    move_key: "prev_week" (statewide) or "prev_week_cls" (class) draws the
    weekly arrows; None for the nightly graphics."""
    if not teams:
        return
    off_rank = {id(t): i + 1 for i, t in enumerate(sorted(teams, key=lambda t: -t["off"]))}
    def_rank = {id(t): i + 1 for i, t in enumerate(sorted(teams, key=lambda t: -t["def"]))}
    ranked = sorted(teams, key=lambda t: -t["ovr"])
    top = ranked[:TOP_N]

    n = len(top)
    last_bottom = ROW_TOP0 + (n - 1) * ROW_PITCH + ROW_H
    rule_y = last_bottom + 30
    H = rule_y + 93

    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)

    # top bar, handle, logo
    d.rectangle((0, 0, W, 9), fill=GOLD)
    d.text((50, 81), HANDLE, font=body(20), fill=GRAY, anchor="ls")
    if brand_logo is not None:
        bl = fit_image(brand_logo, 150, 120)
        img.paste(bl, (1110 - bl.width, 92 - bl.height // 2), bl)

    # titles
    tfont = head(76)
    while text_w(d, title, tfont) > W - 140 and tfont.size > 40:
        tfont = head(tfont.size - 2)
    d.text((W / 2, 249), title, font=tfont, fill=NAVY, anchor="ms")
    sub = f"THROUGH {through.strftime('%B').upper()} {ordinal(through.day).upper()} {EVENT_WORD}"
    d.text((W / 2, 305), sub, font=head(42, 700), fill=NAVY, anchor="ms")
    draw_spaced(d, W / 2, 342, NOTE_TEXT, body(18), GOLD_TEXT, 1.5)
    d.rectangle((80, 365, 1080, 367), fill=GOLD)

    L = LAYOUT["weekly" if move_key else "nightly"]
    NAME_X, NAME_MAX_W = L["name_x"], L["name_max"]

    # column headers
    d.text((L["rank_x"], 400), "RANK", font=body(18), fill=GRAY, anchor="ms")
    d.text((NAME_X, 400), "TEAM", font=body(18), fill=GRAY, anchor="ls")
    d.text((1087, 400), "OVR RATING", font=body(18), fill=GRAY, anchor="rs")

    f_name0 = head(52)
    f_lbl, f_val, f_sup = body(20), body(29), body(15)
    f_ovr = body(36)
    f_move = body(22)

    for i, t in enumerate(top):
        y = ROW_TOP0 + i * ROW_PITCH
        if i % 2 == 0:
            d.rectangle((ROW_X0, y, ROW_X1, y + ROW_H), fill=ROW_SHADE)

        cy = y + 55

        # weekly movement arrow, far left
        if move_key and t.get("has_prev_week"):
            draw_move(d, L["move_x"], cy, t.get(move_key), i + 1, f_move)

        # rank
        draw_rank(img, d, L["rank_x"], cy, i + 1)

        # team logo
        logo = get_team_logo(t)
        if logo is not None:
            lg = fit_image(logo, 60, 60)
            img.paste(lg, (L["logo_x"] - lg.width // 2, cy - lg.height // 2), lg)

        # team name (shrink if long)
        f_name = f_name0
        while text_w(d, t["name"], f_name) > NAME_MAX_W and f_name.size > 30:
            f_name = head(f_name.size - 2)
        name_base = y + 54 if SHOW_OFF_DEF else y + 74
        d.text((NAME_X, name_base), t["name"], font=f_name, fill=NAVY, anchor="ls")

        # OFF / DEF line
        if SHOW_OFF_DEF:
            x = NAME_X
            base = y + 96
            for lbl, val, rk in (("OFF", t["off"], off_rank[id(t)]),
                                 ("DEF", t["def"], def_rank[id(t)])):
                d.text((x, base), lbl, font=f_lbl, fill=GRAY, anchor="ls")
                x += text_w(d, lbl, f_lbl) + 8
                vs = f"{val:.{DECIMALS}f}"
                d.text((x, base), vs, font=f_val, fill=NAVY, anchor="ls")
                x += text_w(d, vs, f_val) + 4
                os_ = ordinal(rk)
                d.text((x, base - 20), os_, font=f_sup, fill=NAVY, anchor="ls")
                x += text_w(d, os_, f_sup) + 32

        # OVR rating (the rank is already in the left column)
        d.text((OVR_RIGHT, cy), f"{t['ovr']:.{DECIMALS}f}", font=f_ovr, fill=GOLD_TEXT, anchor="rm")

    # footer
    d.rectangle((80, rule_y - 1, 1080, rule_y), fill=GOLD)
    d.text((W / 2, rule_y + 43), SITE, font=body(20), fill=GRAY, anchor="ms")
    if move_key and move_since:
        since = f"\u25B2\u25BC VS. {move_since.strftime('%b').upper()} {move_since.day} RANKINGS"
        d.text((80, rule_y + 43), since, font=body(16), fill=GRAY, anchor="ls")

    img.save(out_path, optimize=True)
    print(f"Saved {out_path}")


# ----------------------------------------------------------------------------
# Combined graphic: top 5 of every class on one 1200x1500 image (4:5, the
# largest size X and Facebook show uncropped in a phone feed).
# ----------------------------------------------------------------------------
COMBINED_TOP_N = 10      # 5 = bigger text (2 x 3 grid); 10 = all of every top 10 (3 x 2 grid)
# Shorter names for this graphic only, where the full name won't fit.
SHORT_NAMES = {
    "Christian Brothers College": "CBC",
    "Chaminade College Prep": "Chaminade",
    "Westminster Christian Academy": "Westminster Christian",
    "Summit Christian Academy": "Summit Christian",
    "Faith Christian Academy": "Faith Christian",
    "Miller Career Academy": "Miller Career Acad.",
    "West Nodaway with Nodaway-Holt": "West Nodaway/N-H",
    "Incarnate Word Academy": "Incarnate Word",
    "Cardinal Ritter College Prep": "Cardinal Ritter",
    "Lutheran South Academy": "Lutheran South",
    "Valley with Bismarck": "Valley/Bismarck",
    "Lincoln College Prep": "Lincoln Prep",
    "Lutheran St. Charles": "Lutheran St. Chas.",
    "Logan-Rogersville": "Logan-Rogersville",
}


def short_name(name):
    if name in SHORT_NAMES:
        return SHORT_NAMES[name]
    return name


def mini_tile(img, d, cx, cy, n, size=42):
    paste_rounded_rect(img, cx, cy, size, size, 9, NAVY)
    d.text((cx, cy + 1), str(n), font=head(30), fill=WHITE, anchor="mm")


def render_combined(through, teams, out_path, brand_logo, week_date, move_since=None,
                    top_n=None):
    """Top `top_n` of each class (COMBINED_TOP_N by default), classes 6 -> 1.
    Top 5 = a 2 x 3 grid of cards; top 6-10 = a 3 x 2 grid, so all six
    classes still fit on one 1200x1500 image.
    move_since set = draw weekly arrows (prev_week_cls vs. class rank)."""
    top_n = top_n or COMBINED_TOP_N
    CW, CH = 1200, 1500
    img = Image.new("RGB", (CW, CH), WHITE)
    d = ImageDraw.Draw(img)

    # header
    d.rectangle((0, 0, CW, 10), fill=GOLD)
    d.text((44, 66), HANDLE, font=body(20), fill=GRAY, anchor="ls")
    if brand_logo is not None:
        bl = fit_image(brand_logo, 130, 104)
        img.paste(bl, (CW - 44 - bl.width, 70 - bl.height // 2), bl)
    title = f"{SPORT_TITLE} RANKINGS"
    tfont = head(74)
    while text_w(d, title, tfont) > CW - 330 and tfont.size > 44:
        tfont = head(tfont.size - 2)
    d.text((CW / 2, 196), title, font=tfont, fill=NAVY, anchor="ms")
    sub = f"THROUGH {through.strftime('%b').upper()} {through.day} {EVENT_WORD}"
    d.text((CW / 2, 244), sub, font=head(36, 700), fill=NAVY, anchor="ms")
    d.rectangle((44, 270, CW - 44, 272), fill=GOLD)

    classes = sorted({t["cls"] for t in teams if t["cls"] is not None}, reverse=True)[:6]
    cols = 3 if top_n > 5 else 2
    grid_rows = (len(classes) + cols - 1) // cols
    gx0, gy0, gap = 30 if cols == 3 else 44, 290, 16 if cols == 3 else 22
    footer_h = 96 if move_since is not None else 70
    card_w = (CW - 2 * gx0 - gap * (cols - 1)) // cols
    card_h = (CH - gy0 - footer_h - gap * (grid_rows - 1)) // grid_rows
    head_h = 46 if cols == 3 else 50
    row_h = (card_h - head_h - 6) // top_n
    small = cols == 3
    f_cls = head(32 if small else 34)
    f_move = body(14 if small else 17)
    f_ovr = body(20 if small else 25)
    tile = 30 if small else 42
    logo_sz = min(30 if small else 40, row_h - 6)
    name_max = 28 if small else 34

    for k, c in enumerate(classes):
        col, row = k % cols, k // cols
        x0 = gx0 + col * (card_w + gap)
        y0 = gy0 + row * (card_h + gap)
        x1 = x0 + card_w
        d.rectangle((x0, y0, x1, y0 + card_h), outline=ROW_SHADE, width=2)
        d.rectangle((x0, y0, x1, y0 + head_h), fill=NAVY)
        d.text((x0 + 14, y0 + head_h / 2 + 2), f"CLASS {c}", font=f_cls, fill=GOLD, anchor="lm")
        d.text((x1 - 14, y0 + head_h / 2 + 1), "OVR", font=body(13 if small else 15),
               fill=(200, 208, 222), anchor="rm")

        ranked = sorted([t for t in teams if t["cls"] == c], key=lambda t: -t["ovr"])
        for i, t in enumerate(ranked[:top_n]):
            ry = y0 + head_h + 3 + i * row_h
            cy = ry + row_h // 2
            if i % 2 == 0:
                d.rectangle((x0 + 2, ry, x1 - 2, ry + row_h - 1), fill=ROW_SHADE)
            if move_since is not None:
                if t.get("has_prev_week"):
                    draw_move(d, x0 + (22 if small else 30), cy, t.get("prev_week_cls"), i + 1, f_move)
                tile_x = x0 + (58 if small else 80)
            else:
                tile_x = x0 + (26 if small else 34)
            logo_x = tile_x + tile // 2 + 6 + logo_sz // 2
            name_x = logo_x + logo_sz // 2 + 8
            paste_rounded_rect(img, tile_x, cy, tile, tile, 7 if small else 9, NAVY)
            d.text((tile_x, cy + 1), str(i + 1), font=head(22 if small else 30), fill=WHITE, anchor="mm")
            logo = get_team_logo(t)
            if logo is not None:
                lg = fit_image(logo, logo_sz, logo_sz)
                img.paste(lg, (logo_x - lg.width // 2, cy - lg.height // 2), lg)
            ovr_s = f"{t['ovr']:.{DECIMALS}f}"
            ovr_left = x1 - 12 - text_w(d, ovr_s, f_ovr)
            nm = short_name(t["name"])
            f_name = head(name_max)
            while text_w(d, nm, f_name) > ovr_left - name_x - 8 and f_name.size > 18:
                f_name = head(f_name.size - 1)
            d.text((name_x, cy + 2), nm, font=f_name, fill=NAVY, anchor="lm")
            d.text((x1 - 12, cy + 1), ovr_s, font=f_ovr, fill=GOLD_TEXT, anchor="rm")

    # footer
    fy = gy0 + grid_rows * card_h + (grid_rows - 1) * gap + 16
    d.rectangle((44, fy, CW - 44, fy + 2), fill=GOLD)
    d.text((CW / 2, fy + 40), f"Every team, every class at {SITE}",
           font=body(21), fill=NAVY, anchor="ms")
    if move_since is not None:
        d.text((CW / 2, fy + 70),
               f"\u25B2\u25BC = change in class rank since the {move_since.strftime('%b')} {move_since.day} rankings",
               font=body(16), fill=GRAY, anchor="ms")

    img.save(out_path)
    print(f"Saved {out_path}")


TOP_STATEWIDE_N = 25


def render_statewide_top(through, teams, out_path, brand_logo, move_since=None, top_n=None):
    """Top `top_n` statewide (all classes), one row each, on 1200x1500."""
    top_n = top_n or TOP_STATEWIDE_N
    CW, CH = 1200, 1500
    img = Image.new("RGB", (CW, CH), WHITE)
    d = ImageDraw.Draw(img)

    d.rectangle((0, 0, CW, 10), fill=GOLD)
    d.text((44, 66), HANDLE, font=body(20), fill=GRAY, anchor="ls")
    if brand_logo is not None:
        bl = fit_image(brand_logo, 130, 104)
        img.paste(bl, (CW - 44 - bl.width, 70 - bl.height // 2), bl)
    title = f"TOP {top_n} {SPORT_TITLE}"
    tfont = head(74)
    while text_w(d, title, tfont) > CW - 330 and tfont.size > 44:
        tfont = head(tfont.size - 2)
    d.text((CW / 2, 196), title, font=tfont, fill=NAVY, anchor="ms")
    sub = f"ALL CLASSES  \u00B7  THROUGH {through.strftime('%b').upper()} {through.day} {EVENT_WORD}"
    d.text((CW / 2, 244), sub, font=head(36, 700), fill=NAVY, anchor="ms")
    d.rectangle((44, 270, CW - 44, 272), fill=GOLD)

    # column headers
    x0, x1 = 44, CW - 44
    hy = 300
    move = move_since is not None
    tile_x = x0 + (88 if move else 36)
    logo_x = tile_x + 58
    name_x = logo_x + 32
    off_r, def_r, ovr_r = x1 - 250, x1 - 140, x1 - 16
    f_hdr = body(15)
    d.text((tile_x, hy), "RANK", font=f_hdr, fill=GRAY, anchor="mm")
    d.text((name_x, hy), "TEAM", font=f_hdr, fill=GRAY, anchor="lm")
    d.text((off_r, hy), "OFF", font=f_hdr, fill=GRAY, anchor="rm")
    d.text((def_r, hy), "DEF", font=f_hdr, fill=GRAY, anchor="rm")
    d.text((ovr_r, hy), "OVR", font=f_hdr, fill=GRAY, anchor="rm")

    footer_h = 96 if move else 70
    y_top = hy + 18
    row_h = (CH - footer_h - y_top) // top_n
    ranked = sorted(teams, key=lambda t: -t["ovr"])[:top_n]
    f_move, f_ovr, f_sub, f_cls = body(18), body(28), body(23), body(16)
    for i, t in enumerate(ranked):
        ry = y_top + i * row_h
        cy = ry + row_h // 2
        if i % 2 == 0:
            d.rectangle((x0, ry, x1, ry + row_h - 1), fill=ROW_SHADE)
        if move:
            if t.get("has_prev_week"):
                draw_move(d, x0 + 36, cy, t.get("prev_week"), i + 1, f_move)
        paste_rounded_rect(img, tile_x, cy, 40, 40, 8, NAVY)
        d.text((tile_x, cy + 1), str(i + 1), font=head(29), fill=WHITE, anchor="mm")
        logo = get_team_logo(t)
        if logo is not None:
            lg = fit_image(logo, 40, 40)
            img.paste(lg, (logo_x - lg.width // 2, cy - lg.height // 2), lg)
        cls_txt = f"CLASS {t['cls']}" if t["cls"] is not None else ""
        nm = t["name"]
        f_name = head(38)
        max_w = off_r - 70 - name_x - (text_w(d, cls_txt, f_cls) + 14 if cls_txt else 0)
        while text_w(d, nm, f_name) > max_w and f_name.size > 22:
            f_name = head(f_name.size - 1)
        d.text((name_x, cy + 2), nm, font=f_name, fill=NAVY, anchor="lm")
        if cls_txt:
            d.text((name_x + text_w(d, nm, f_name) + 12, cy + 2), cls_txt, font=f_cls, fill=GRAY, anchor="lm")
        d.text((off_r, cy + 1), f"{t['off']:.1f}", font=f_sub, fill=NAVY, anchor="rm")
        d.text((def_r, cy + 1), f"{t['def']:.1f}", font=f_sub, fill=NAVY, anchor="rm")
        d.text((ovr_r, cy + 1), f"{t['ovr']:.{DECIMALS}f}", font=f_ovr, fill=GOLD_TEXT, anchor="rm")

    fy = y_top + top_n * row_h + 14
    d.rectangle((44, fy, CW - 44, fy + 2), fill=GOLD)
    d.text((CW / 2, fy + 40), f"Every team, every class at {SITE}", font=body(21), fill=NAVY, anchor="ms")
    if move:
        d.text((CW / 2, fy + 70),
               f"\u25B2\u25BC = change in statewide rank since the {move_since.strftime('%b')} {move_since.day} rankings",
               font=body(16), fill=GRAY, anchor="ms")
    img.save(out_path)
    print(f"Saved {out_path}")


def send_email(subject, body, attachments=()):
    """Gmail via an app password (same setup as the Big Matchups email)."""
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
    for ap in attachments:
        with open(ap, "rb") as f:
            msg.add_attachment(f.read(), maintype="image", subtype="png",
                               filename=os.path.basename(ap))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as smtp:
        smtp.login(user, pw)
        smtp.send_message(msg)
    print(f"Emailed {len(attachments)} graphic(s) to {to}")


def main():
    weekly = "--weekly" in sys.argv[1:]
    email = "--email" in sys.argv[1:]
    saved = []
    ensure_fonts()
    out_dir = WEEKLY_DIR if weekly else OUT_DIR
    os.makedirs(out_dir, exist_ok=True)

    teams = load_ratings()
    if not teams:
        sys.exit("No teams loaded -- nothing to draw.")

    # fill in class from classifications.json where missing
    if any(t["cls"] is None for t in teams):
        cmap = load_class_map()
        for t in teams:
            if t["cls"] is None:
                t["cls"] = cmap.get(norm(t["name"])) or cmap.get(norm(t["slug"]))
        missing = [t["name"] for t in teams if t["cls"] is None]
        if missing:
            print(f"  {len(missing)} teams have no class (left off class graphics): "
                  + ", ".join(missing[:15]) + (" ..." if len(missing) > 15 else ""))

    through = find_through_date()
    print(f"Through date: {through.isoformat()}")

    brand = load_brand_logo()
    if brand is None:
        print(f"  WARNING: no brand logo ({BRAND_LOGO} not in repo, BRAND_LOGO_URL not set)")

    since = None
    if weekly:
        since = load_prev_week_date()
        if since is None:
            print("  No earlier weekly snapshot yet -- weekly graphics will have no arrows this week.")
        else:
            print(f"Weekly arrows vs. the {since.isoformat()} rankings")

    if weekly or "--combined" in sys.argv[1:]:
        # one image with the top 5 of every class, for X / Facebook
        week_date = datetime.now(ZoneInfo("America/Chicago")).date()
        p = os.path.join(out_dir, f"{FILE_PREFIX}_combined_{SEASON}.png")
        render_combined(through, teams, p, brand, week_date, move_since=since if weekly else None)
        saved.append(p)
        # statewide top 25, all classes
        p = os.path.join(out_dir, f"{FILE_PREFIX}_top{TOP_STATEWIDE_N}_{SEASON}.png")
        render_statewide_top(through, teams, p, brand, move_since=since if weekly else None)
        saved.append(p)

    p = os.path.join(out_dir, f"{FILE_PREFIX}_all_classes_{SEASON}.png")
    render(f"{SEASON_LABEL} {SPORT_TITLE} RANKINGS", through, teams, p, brand,
           move_key="prev_week" if weekly else None, move_since=since)
    saved.append(p)

    for c in sorted({t["cls"] for t in teams if t["cls"] is not None}):
        scope = [t for t in teams if t["cls"] == c]
        p = os.path.join(out_dir, f"{FILE_PREFIX}_class_{c}_{SEASON}.png")
        render(f"CLASS {c} {SPORT_TITLE} RANKINGS", through, scope, p, brand,
               move_key="prev_week_cls" if weekly else None, move_since=since)
        saved.append(p)

    if email:
        today = datetime.now(ZoneInfo("America/Chicago")).date()
        kind = "Rankings Update" if weekly else "Rankings"
        subject = (f"{SPORT_TITLE.title()} {kind} graphics - "
                   f"{today.strftime('%a, %b')} {today.day}")
        lines = [f"{SPORT_TITLE.title()} {kind} graphics, games through "
                 f"{through.strftime('%b')} {through.day}.", ""]
        if weekly:
            if since:
                lines.append(f"Arrows show the change since the {since.strftime('%b')} {since.day} rankings.")
            else:
                lines.append("No arrows this week (no earlier weekly snapshot yet).")
            lines.append("")
        lines.append("Attached: all classes on one image (for X / Facebook), the statewide top 25, the statewide top 10, "
                     "and each class (" + str(len(saved)) + " images).")
        lines.append("")
        lines.append("- All MO Sports")
        try:
            send_email(subject, "\n".join(lines), saved)
        except Exception as e:
            print(f"  WARNING: email failed: {e}")


if __name__ == "__main__":
    main()
