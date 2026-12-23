#!/usr/bin/env python3
"""Builds the mixed-media profile cards.

    python3 scripts/build.py            # refresh live GitHub numbers, then render
    python3 scripts/build.py --offline  # render from data/live.json

Each card is composed as a raster collage (Pillow + cairosvg) and wrapped in a
small SVG that rounds its corners and carries the gutter, so the README can lay
cards side by side as a bento grid.
"""
import base64, datetime as dt, io, json, math, os, random, re, sys, urllib.parse, urllib.request

from PIL import Image, ImageDraw, ImageOps

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collage as C
from collage import BLUE, INK, RED, WHITE, px

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA, ART, OUT = (os.path.join(ROOT, d) for d in ("data", "art", "assets"))
G = 8
GRAPHITE = (92, 94, 100)

# ------------------------------------------------------------------ live data

def api(path, token):
    req = urllib.request.Request("https://api.github.com" + path, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "profile-readme-builder"})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r), r.headers.get("Link", "")


def fetch_live(profile, live):
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    owner = profile["owner"]

    def attempt(label, fn):
        try:
            fn()
        except Exception as e:  # keep cached values; never fail the build
            print(f"  ! {label}: {e}", file=sys.stderr)

    def user():
        live["public_repos"] = api(f"/users/{owner}", token)[0]["public_repos"]
    attempt("user", user)

    today = dt.datetime.now(dt.timezone.utc).date()
    if token:
        def contrib():
            q = ("query($l:String!){user(login:$l){contributionsCollection{contributionCalendar{"
                 "totalContributions weeks{contributionDays{date contributionCount contributionLevel}}}}}}")
            req = urllib.request.Request("https://api.github.com/graphql",
                                         data=json.dumps({"query": q, "variables": {"l": owner}}).encode(),
                                         headers={"Authorization": "Bearer " + token, "User-Agent": "profile-readme-builder"})
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r)
            cal = d["data"]["user"]["contributionsCollection"]["contributionCalendar"]
            live["contributions"] = cal["totalContributions"]
            levels = {"NONE": 0, "FIRST_QUARTILE": 1, "SECOND_QUARTILE": 2, "THIRD_QUARTILE": 3, "FOURTH_QUARTILE": 4}
            days = [(c["date"], c["contributionCount"], levels.get(c["contributionLevel"], 0))
                    for w in cal["weeks"] for c in w["contributionDays"]]
            live["streak"] = streaks(days, today)
            live["calendar"] = [list(x) for x in days[-7 * 19:]]
        attempt("contributions", contrib)

    def commits_year():
        q = f"author:{owner} committer-date:>={today.year}-01-01"
        live["commits_year"] = api("/search/commits?per_page=1&q=" + urllib.parse.quote(q), token)[0]["total_count"]
    attempt("commits this year", commits_year)

    def prs():
        q = f"author:{owner} is:pr is:merged"
        live["prs_merged"] = api("/search/issues?per_page=1&q=" + urllib.parse.quote(q), token)[0]["total_count"]
    attempt("merged PRs", prs)

    def busiest():
        since = (today - dt.timedelta(days=30)).isoformat()
        q = urllib.parse.quote(f"author:{owner} committer-date:>={since}")
        items = api(f"/search/commits?per_page=100&sort=committer-date&q={q}", token)[0]["items"]
        tally = {}
        for it in items:
            repo = it["repository"]
            if not repo.get("private") and repo["full_name"].lower() != f"{owner}/{owner}".lower():
                tally[repo["full_name"]] = tally.get(repo["full_name"], 0) + 1
        if tally:
            live["busiest"] = max(tally, key=tally.get)
    attempt("busiest repo", busiest)

    repos = []
    for p in profile["projects"]:
        for r in p.get("repos") or ([p["repo"]] if p.get("repo") else []):
            if r not in repos:
                repos.append(r)
    for repo in repos:
        rec = live.setdefault("repos", {}).setdefault(repo, {})

        def one(repo=repo, rec=rec):
            rec["pushed_at"] = api(f"/repos/{repo}", token)[0]["pushed_at"]
            commits, link = api(f"/repos/{repo}/commits?per_page=1", token)
            m = re.search(r'[?&]page=(\d+)>; rel="last"', link)
            rec["commits"] = int(m.group(1)) if m else len(commits)
            if commits:
                rec["latest"] = commits[0]["commit"]["message"].split("\n")[0]
                rec["latest_at"] = commits[0]["commit"]["author"]["date"]
            rec["languages"] = api(f"/repos/{repo}/languages", token)[0]
        attempt(repo, one)
    live["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def streaks(days, today):
    """days: [(iso, count, level)] oldest first. A day with no contributions yet
    today doesn't break the streak; the run is counted up to yesterday."""
    active = {d for d, n, lvl in days if (n or lvl)}
    cur, d = 0, today
    if d.isoformat() not in active:
        d -= dt.timedelta(days=1)
    while d.isoformat() in active:
        cur, d = cur + 1, d - dt.timedelta(days=1)
    since = (d + dt.timedelta(days=1)).isoformat() if cur else None
    best = run = 0
    for iso, n, lvl in days:
        run = run + 1 if iso in active else 0
        best = max(best, run)
    last30 = sum(1 for i in range(30) if (today - dt.timedelta(days=i)).isoformat() in active)
    return {"current": cur, "since": since, "longest": best, "active_30": last30, "as_of": today.isoformat()}


def day(iso):
    return dt.datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%-d %b") if iso else "—"

# ------------------------------------------------------------------ helpers

def canvas(w, h, base=(243, 243, 239), seed=1, grid=False):
    c = C.paper(w, h, base, seed=seed)
    if grid:
        C.grid(c)
    return c


def art(name):
    return Image.open(os.path.join(ART, name)).convert("RGBA")


def wrap(text, face, size, maxw):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if C.text_width(t, face, size) <= maxw:
            cur = t
        else:
            lines.append(cur)
            cur = w
    return lines + [cur]


def para(cv, x, y, text, face, size, lh, maxw, fill=INK):
    for i, line in enumerate(wrap(text, face, size, maxw)):
        C.text(cv, x, y + i * lh, line, face, size, fill)


def note(cv, x, y, text, size=26, fill=RED, angle=0.0):
    return C.text(cv, x, y, text, "Pen", size, fill, angle=angle)


def clipping(img, w, h, sides="tblr", seed=3, amp=4):
    return C.tear(C.fit_image(img, w, h), sides, amp=amp, seed=seed)


def save(name, cv, w, h, title):
    """Write the collage as JPEG inside an SVG that rounds it and adds the gutter."""
    os.makedirs(OUT, exist_ok=True)
    img = C.finish(cv)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80, optimize=True, progressive=True)
    b64 = base64.b64encode(buf.getvalue()).decode()
    W, H = w + 2 * G, h + 2 * G
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
           f'aria-label="{title}"><title>{title}</title><defs><clipPath id="r"><rect x="{G}" y="{G}" width="{w}" '
           f'height="{h}" rx="18"/></clipPath></defs><image href="data:image/jpeg;base64,{b64}" x="{G}" y="{G}" '
           f'width="{w}" height="{h}" clip-path="url(#r)"/></svg>')
    with open(os.path.join(OUT, name + ".svg"), "w") as f:
        f.write(svg)
    img.save(os.path.join(ROOT, ".preview", name + ".png")) if os.path.isdir(os.path.join(ROOT, ".preview")) else None

def stamp(cv, cx, cy, lines, angle=0, color=RED, w=150):
    """A rubber stamp: outlined box, condensed caps, worn ink."""
    lay = Image.new("RGBA", (px(w + 20), px(30 + 26 * len(lines))), (0, 0, 0, 0))
    hh = 10 + 26 * len(lines)
    d = ImageDraw.Draw(lay)
    d.rounded_rectangle([px(10), px(10), px(w + 10), px(10 + hh)], radius=px(6), outline=color + (255,), width=px(2.6))
    for i, line in enumerate(lines):
        f = C.font("BrDisplayCond", 24 if i == 0 else 15)
        d.text((px(10 + w / 2), px(14 + 24 + i * 26)), line, font=f, fill=color + (255,), anchor="ms")
    lay = C._grit(lay, 5, keep=0.8, blur=1.2)
    C.place(cv, lay, cx, cy, angle=angle, drop=False)

# ------------------------------------------------------------------ cards

def hero(p, live):
    w, h = 744, 504
    cv = canvas(w, h, (240, 240, 236), seed=11)
    sheet = C.grid(C.paper(600, 330, (246, 246, 243), seed=12))
    C.place(cv, C.tear(sheet, "rb", amp=4, seed=13), 270, 150, angle=-1.5)
    # blue paint first, so the type sits on top of it
    C.brush(cv, [(-20, 140), (180, 96), (420, 128), (560, 70)], width=70, seed=3)
    C.brush(cv, [(300, 470), (420, 380), (520, 420), (640, 330)], width=48, seed=8)
    # stacked condensed type, bleeding off the left edge
    C.text(cv, 14, 238, "ANUVAB", "BrDisplayCond", 236, INK, spacing=-6)
    C.text(cv, 14, 434, "DAS", "BrDisplayCond", 236, INK, spacing=-6)
    # the avatar as a photocopied, torn clipping, taped on
    cat = C.photocopy(art("avatar.png"), contrast=1.5)
    clip = C.tear(C.fit_image(cat, 210, 236), "tblr", amp=3, seed=21)
    C.place(cv, clip, 628, 352, angle=-5)
    C.place(cv, C.tape(96, 26, seed=4), 622, 232, angle=8, drop=False)
    C.place(cv, C.tape(80, 24, seed=9), 692, 468, angle=-24, drop=False)
    # graphite schematic doodle, an op-amp and a resistor
    C.pen(cv, [(404, 30), (404, 82), (450, 56), (404, 30)], width=1.6, color=GRAPHITE, seed=5)
    C.pen(cv, [(374, 44), (404, 44)], width=1.6, color=GRAPHITE, seed=6)
    C.pen(cv, [(374, 70), (404, 70)], width=1.6, color=GRAPHITE, seed=7)
    C.pen(cv, [(450, 56)] + C.zigzag(458, 56, 512, n=8, h=6, seed=2) + [(540, 56)], width=1.6, color=GRAPHITE, seed=8)
    # red pen
    note(cv, 330, 300, "me, mid-deadlift", 30, angle=-4)
    C.arrow(cv, (440, 316), (500, 300), (526, 334), seed=3)
    stamp(cv, 668, 78, ["INTERNSHIPS", "OPEN FOR 2027"], angle=-7, w=132)
    # credential, pasted beside the surname
    cred = C.label("EX-VOLVO SWE", "BrDisplayCond", 44, fg=WHITE, bg=(17, 17, 19), pad=(12, 2), seed=33)
    C.place(cv, cred, 318, 372, angle=-3, anchor="tl")
    # caption on a torn strip
    strip = C.label("Embedded systems + full-stack, from Kolkata.", "BrTextBold", 15, seed=31)
    C.place(cv, strip, 196, 470, angle=-1.5)
    save("hero", cv, w, h, "Anuvab Das, ex-Volvo software engineer. Embedded systems and full-stack, from Kolkata. Open to internships in 2027.")
    return cv



def sticker(img, size, border=10):
    """Die-cut sticker: the image with a white border around its alpha."""
    im = img.copy()
    im.thumbnail((px(size), px(size)), Image.LANCZOS)
    pad = px(border) * 2
    base = Image.new("RGBA", (im.width + pad, im.height + pad), (0, 0, 0, 0))
    base.paste(im, (pad // 2, pad // 2), im)
    a = base.getchannel("A").point(lambda v: 255 if v > 40 else 0)
    from PIL import ImageFilter
    for _ in range(3):
        a = a.filter(ImageFilter.MaxFilter(px(border) // 3 * 2 + 1))
    out = Image.new("RGBA", base.size, (252, 252, 250, 0))
    out.putalpha(a)
    white = Image.new("RGBA", base.size, (252, 252, 250, 255))
    out = Image.composite(white, out, a)
    out.alpha_composite(base)
    return out


def scrap(w, h, base, seed, sides="tblr", amp=3, grid=False):
    p = C.paper(w, h, base, seed=seed)
    if grid:
        C.grid(p)
    return C.tear(p, sides, amp=amp, seed=seed)


def pulse(p, live):
    """Streak card: a torn tear-off calendar page, four stat scraps, a stamped heatmap."""
    w, h = 424, 504
    cv = canvas(w, h, (226, 226, 222), seed=21)
    st = live.get("streak") or {}
    cur, best = st.get("current", 0), st.get("longest", 0)

    # tear-off calendar page with the streak
    pw, ph = 232, 212
    page = C.paper(pw, ph, WHITE, seed=31)
    d = ImageDraw.Draw(page)
    d.rectangle([0, 0, px(pw), px(44)], fill=RED + (255,))
    d.text((px(pw / 2), px(31)), "DAY STREAK", font=C.font("BrDisplayCond", 26), fill=WHITE + (255,), anchor="ms")
    for hx in (34, pw - 34):  # binder holes
        d.ellipse([px(hx - 6), px(8), px(hx + 6), px(20)], fill=(226, 226, 222, 255))
    num = str(cur)
    size = 178
    while C.text_width(num, "BrDisplayCond", size, spacing=-4) > pw - 30:
        size -= 6
    f = C.font("BrDisplayCond", size)
    tw = C.text_width(num, "BrDisplayCond", size, spacing=-4)
    xx = (pw - tw) / 2
    for ch in num:
        d.text((px(xx), px(176)), ch, font=f, fill=INK + (255,), anchor="ls")
        xx += f.getlength(ch) / C.S - 4
    if st.get("since"):
        sub = "days in a row, since " + day(st["since"])
    else:
        sub = "fresh start today"
    d.text((px(pw / 2), px(200)), sub, font=C.font("BrTextBold", 13), fill=INK + (255,), anchor="ms")
    page = C.tear(page, "b", amp=4, seed=32)
    C.place(cv, page, 136, 136, angle=-3)
    C.place(cv, C.tape(76, 22, seed=33), 140, 30, angle=4, drop=False)

    # four stat scraps down the right side
    stats = [
        (f"{live.get('contributions', 0):,}", "contributions, 12 months", WHITE, INK),
        (f"{live.get('commits_year', 0):,}", f"commits in {st.get('as_of', '2026')[:4]}", (17, 17, 19), WHITE),
        (f"{live.get('prs_merged', 0)}", "pull requests merged", (246, 236, 70), INK),
        (f"{st.get('active_30', 0)}/30", "days active this month", BLUE, WHITE),
    ]
    for i, (val, lab, bg, fg) in enumerate(stats):
        sc = C.paper(146, 54, bg, seed=140 + i)
        dd = ImageDraw.Draw(sc)
        dd.text((px(10), px(33)), val, font=C.font("BrDisplayCond", 34), fill=fg + (255,), anchor="ls")
        dd.text((px(11), px(47)), lab, font=C.font("BrTextBold", 11), fill=fg + (255,), anchor="ls")
        sc = C.tear(sc, "tblr", amp=2.2, seed=150 + i)
        C.place(cv, sc, 336, 46 + i * 60, angle=[2.5, -1.8, 1.4, -2.6][i])

    # pen note on the record
    if cur and cur >= best:
        msg = "longest run this year, still going"
    elif best:
        msg = f"best run this year: {best} days"
    else:
        msg = "first square goes in today"
    note(cv, 22, 272, msg, 25, angle=-1.5)

    # stamped heatmap, last 18 weeks, Sunday on top
    cal = live.get("calendar") or []
    cell, gap = 17, 4
    weeks = 18
    x0, y0 = 24, 292
    lay = Image.new("RGBA", cv.size, (0, 0, 0, 0))
    dl = ImageDraw.Draw(lay)
    rnd = random.Random(7)
    alpha = [0, 95, 150, 205, 255]
    if cal:
        last = dt.date.fromisoformat(cal[-1][0])
        start = last - dt.timedelta(days=(last.weekday() + 1) % 7 + 7 * (weeks - 1))  # a Sunday
        cal = [c for c in cal if c[0] >= start.isoformat()]
        col0 = (dt.date.fromisoformat(cal[0][0]) - start).days
        last_xy = None
        for k, (iso, n, lvl) in enumerate(cal):
            pos = k + col0
            col, row = pos // 7, pos % 7
            if col >= weeks:
                break
            cx = x0 + col * (cell + gap) + cell / 2 + rnd.uniform(-0.8, 0.8)
            cy = y0 + row * (cell + gap) + cell / 2 + rnd.uniform(-0.8, 0.8)
            a = math.radians(rnd.uniform(-6, 6))
            pts = []
            for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                hx, hy = sx * cell / 2 * rnd.uniform(.93, 1.0), sy * cell / 2 * rnd.uniform(.93, 1.0)
                pts.append((px(cx + hx * math.cos(a) - hy * math.sin(a)), px(cy + hx * math.sin(a) + hy * math.cos(a))))
            lvl = lvl or (0 if not n else 1)
            if lvl:
                col_ = INK if lvl == 4 else BLUE
                dl.polygon(pts, fill=col_ + (alpha[lvl] if lvl < 4 else 235,))
            else:
                dl.polygon(pts, outline=GRAPHITE + (110,), width=px(1.1))
            last_xy = (cx, cy)
    lay = C._grit(lay, 9, keep=0.86, blur=0.5)
    cv.alpha_composite(lay)
    if cal and last_xy:
        C.pen(cv, C.loop_scribble(last_xy[0], last_xy[1], 15, 13, turns=1.3, seed=12), width=2.2, seed=13)
        C.pen(cv, C.loop_scribble(w - 92, 480, 9, 8, turns=1.2, seed=15), width=2, seed=16)
        note(cv, w - 76, 488, "= today", 23)

    # busiest repo, handwritten
    busy = live.get("busiest")
    if busy:
        name = next((q["title"] for q in p["projects"] if q.get("repo") == busy), busy.split("/")[-1].replace("-", " "))
        note(cv, 22, 488, f"busiest lately: {name}", 24, INK, angle=-1)
    alt = (f"{cur}-day contribution streak, longest this year {best}. "
           f"{live.get('contributions', 0)} contributions in the last 12 months.")
    save("pulse", cv, w, h, alt)


def link_card(l, i):
    w, h = 284, 112
    cv = canvas(w, h, (226, 226, 222), seed=80 + i)
    bases = [(BLUE, WHITE), ((17, 17, 19), WHITE), (WHITE, INK), ((246, 236, 70), INK)]
    bg, fg = bases[i % 4]
    sc = C.paper(w - 26, h - 22, bg, seed=90 + i)
    d = ImageDraw.Draw(sc)
    d.text((px(14), px(58)), l["word"], font=C.font("BrDisplayCond", 56), fill=fg + (255,), anchor="ls")
    d.text((px(16), px(80)), l["value"], font=C.font("BrTextBold", 14), fill=fg + (255,), anchor="ls")
    sc = C.tear(sc, "tblr", amp=2.5, seed=100 + i)
    C.place(cv, sc, w / 2, h / 2, angle=[-1.5, 1.2, -0.8, 1.6][i])
    C.arrow(cv, (w - 70, 38), (w - 40, 20), (w - 26, 48), seed=110 + i, color=RED if bg != (255, 59, 31) else INK)
    save("link-" + l["id"], cv, w, h, f"{l['word']}: {l['value']}")


def hex_agent(p, live):
    rec = live.get("repos", {}).get(p["repo"], {})
    w, h = 784, 444
    cv = canvas(w, h, (242, 242, 238), seed=121)
    C.brush(cv, [(10, 196), (160, 170), (330, 200)], width=62, seed=12)
    tui = art("tui.png").crop((30, 40, 1170, 640))
    shot = C.tear(C.fit_image(tui, 440, 232), "tblr", amp=3, seed=122)
    C.place(cv, shot, 548, 160, angle=3)
    C.place(cv, C.tape(90, 24, seed=123), 452, 52, angle=-14, drop=False)
    C.place(cv, C.tape(90, 24, seed=124), 724, 290, angle=-10, drop=False)
    C.text(cv, 16, 132, "HEX", "BrDisplayCond", 128, INK, spacing=-3)
    C.text(cv, 16, 236, "AGENT", "BrDisplayCond", 128, INK, spacing=-3)
    para(cv, 20, 284, p["desc"], "BrText", 16, 23, 280)
    note(cv, 372, 338, "tests first, then it touches your code", 26, angle=-2)
    C.arrow(cv, (560, 314), (600, 300), (600, 262), seed=125)
    latest = rec.get("latest", "")
    if latest:
        while C.text_width(f"latest commit, {day(rec.get('latest_at'))}: {latest}", "BrText", 14) > 370:
            latest = latest[:-2].rstrip() + "…" if not latest.endswith("…") else latest[:-2] + "…"
        strip = C.label(f"latest commit, {day(rec.get('latest_at'))}: {latest}", "BrText", 14, seed=126)
        C.place(cv, strip, 376, 384, angle=-0.6, anchor="tl")
    commits = rec.get("commits")
    note(cv, 24, 410, f"{commits} commits" if commits else "", 32, INK)
    C.pen(cv, C.loop_scribble(84, 400, 76, 24, turns=1.15, seed=127), width=2.6)
    stamp(cv, 708, 46, [p["tag"]], angle=6, w=84)
    save("hex-agent", cv, w, h, f"Hex Agent: {p['desc']}")


def hex_desktop(p, live):
    rec = live.get("repos", {}).get(p["repo"], {})
    w, h = 384, 444
    cv = canvas(w, h, (226, 226, 222), seed=131)
    C.pen(cv, C.spiral(300, 92, 64, 3.4), width=2.2, color=BLUE, seed=132)
    st = sticker(art("AppIcon-1024.png"), 210, border=9)
    C.place(cv, st, 168, 150, angle=-8)
    C.text(cv, 18, 330, "HEX", "BrDisplayCond", 92, INK, spacing=-2)
    C.text(cv, 18, 404, "DESKTOP", "BrDisplayCond", 92, INK, spacing=-2)
    note(cv, 188, 318, "no Electron!", 28, angle=-6)
    C.pen(cv, C.zigzag(192, 328, 330, n=9, h=4, seed=133), width=2.2)
    note(cv, 22, 432, f"Rust + GPUI   /   {rec.get('commits', '-')} commits", 22, INK)
    save("hex-desktop", cv, w, h, f"Hex Desktop: {p['desc']}")


def screenshot_card(p, live, img_name, name, seed, flip=False):
    w, h = 584, 388
    cv = canvas(w, h, (240, 240, 236) if not flip else (226, 226, 222), seed=seed)
    shot_img = art(img_name)
    clip = C.tear(C.fit_image(shot_img, 400, 214), "tblr", amp=3, seed=seed + 1)
    sx = 250 if not flip else 334
    C.place(cv, clip, sx, 128, angle=-2.5 if not flip else 2.5)
    C.place(cv, C.tape(84, 24, seed=seed + 2), sx - 168, 30, angle=-32, drop=False)
    C.place(cv, C.tape(84, 24, seed=seed + 3), sx + 170, 30, angle=28, drop=False)
    title = C.label(p["title"], "BrDisplay", 46, fg=WHITE, bg=(17, 17, 19), pad=(14, 2), seed=seed + 4)
    C.place(cv, title, 18, 238, angle=-2, anchor="tl")
    para(cv, 30, 346, p["desc"], "BrText", 15, 21, 400)
    stamp(cv, w - 76, 290, ["LIVE"], angle=-8, w=80)
    save(name, cv, w, h, f"{p['title']} {p['desc']}")


def repo_commits(p, live):
    total, seen = 0, False
    for r in p.get("repos") or [p["repo"]]:
        c = (live.get("repos", {}).get(r) or {}).get("commits")
        if c:
            total, seen = total + c, True
    return total if seen else None


def dataflow(p, live):
    w, h = 784, 444
    cv = canvas(w, h, (240, 240, 236), seed=161)
    C.brush(cv, [(470, 120), (600, 96), (790, 118)], width=74, color=(246, 226, 60), seed=16, opacity=0.95)
    shot = C.tear(C.fit_image(art("dataflow.png"), 476, 212), "tblr", amp=3, seed=162)
    C.place(cv, shot, 262, 140, angle=-2)
    C.place(cv, C.tape(92, 24, seed=163), 40, 40, angle=-30, drop=False)
    C.place(cv, C.tape(92, 24, seed=164), 470, 248, angle=-24, drop=False)
    C.text(cv, 528, 132, "DATA", "BrDisplayCond", 132, INK, spacing=-3)
    C.text(cv, 528, 240, "FLOW", "BrDisplayCond", 132, INK, spacing=-3)
    note(cv, 562, 284, "visualiser", 34, BLUE, angle=-4)
    para(cv, 24, 300, p["desc"], "BrText", 16, 23, 430)
    note(cv, 470, 352, "change one file, see what breaks", 26, angle=-2)
    C.arrow(cv, (490, 334), (480, 296), (448, 266), seed=165)
    strip = C.label("Rust + Tauri + React, runs offline", "BrTextBold", 14, seed=166)
    C.place(cv, strip, 500, 380, angle=1.2, anchor="tl")
    commits = repo_commits(p, live)
    note(cv, 26, 414, f"{commits} commits" if commits else "", 32, INK)
    C.pen(cv, C.loop_scribble(84, 404, 74, 24, turns=1.15, seed=167), width=2.6)
    stamp(cv, 724, 300, [p.get("tag", "")], angle=-7, w=80)
    save("dataflow", cv, w, h, f"{p['title']}: {p['desc']}")


def _helmet(w, h, seed):
    """A full-face helmet, side view, cut from yellow paper with a black visor."""
    d = (f"M{px(34)},{px(170)} C{px(8)},{px(130)} {px(10)},{px(60)} {px(70)},{px(28)} "
         f"C{px(130)},{px(-2)} {px(218)},{px(14)} {px(244)},{px(84)} "
         f"L{px(254)},{px(150)} C{px(256)},{px(178)} {px(240)},{px(196)} {px(214)},{px(196)} "
         f"L{px(176)},{px(196)} C{px(158)},{px(176)} {px(120)},{px(172)} {px(90)},{px(176)} "
         f"L{px(34)},{px(170)} Z")
    mask = C._svg_layer((px(w), px(h)), f'<path d="{d}" fill="black"/>').split()[3]
    shell_img = C.paper(w, h, (246, 216, 40), seed=seed)
    shell_img.putalpha(mask)
    visor = (f"M{px(150)},{px(70)} C{px(190)},{px(60)} {px(236)},{px(74)} {px(246)},{px(104)} "
             f"L{px(248)},{px(132)} C{px(210)},{px(130)} {px(170)},{px(124)} {px(146)},{px(112)} "
             f"C{px(136)},{px(98)} {px(138)},{px(78)} {px(150)},{px(70)} Z")
    vmask = C._svg_layer((px(w), px(h)), f'<path d="{visor}" fill="black"/>').split()[3]
    vis = C.paper(w, h, (24, 24, 28), seed=seed + 1)
    vis.putalpha(vmask)
    shell_img.alpha_composite(vis)
    stripe = (f'<path d="M{px(30)},{px(120)} C{px(60)},{px(60)} {px(110)},{px(34)} {px(170)},{px(36)}" '
              f'fill="none" stroke="rgb{RED}" stroke-width="{px(9)}" stroke-linecap="round"/>')
    shell_img.alpha_composite(C._grit(C._svg_layer((px(w), px(h)), stripe), seed, keep=0.9, blur=0.4))
    vent = "".join(f'<path d="M{px(x)},{px(150)} L{px(x + 14)},{px(150)}" stroke="rgb(30,30,34)" '
                   f'stroke-width="{px(3)}" stroke-linecap="round"/>' for x in (190, 212))
    shell_img.alpha_composite(C._svg_layer((px(w), px(h)), vent))
    return shell_img


def smart_helmet(p, live):
    w, h = 384, 444
    cv = canvas(w, h, (226, 226, 222), seed=171)
    C.grid(cv)
    hel = sticker(_helmet(260, 204, 172), 236, border=8)
    C.place(cv, hel, 140, 132, angle=-7)
    chips = [("STM32", "noise cancelling", 54), ("ESP32", "bluetooth audio", 112),
             ("ESP32-S3", "crash + SOS", 170), ("YOLOv8", "blind-spot cam", 228)]
    ends = [(190, 62), (236, 104), (226, 172), (204, 222)]
    for i, (chip, what, y) in enumerate(chips):
        C.pen(cv, [(262, y - 6), ends[i]], width=1.4, color=GRAPHITE, seed=180 + i)
        C.pen(cv, [(ends[i][0] - 2, ends[i][1]), (ends[i][0] + 2, ends[i][1])], width=4, color=GRAPHITE, seed=190 + i)
        C.text(cv, 268, y - 2, chip, "BrTextBold", 13, INK)
        C.text(cv, 268, y + 14, what, "Pen", 18, GRAPHITE)
    C.text(cv, 18, 330, "SMART", "BrDisplayCond", 92, INK, spacing=-2)
    C.text(cv, 18, 404, "HELMET", "BrDisplayCond", 92, INK, spacing=-2)
    note(cv, 24, 262, "crash? it calls for help", 22, angle=-3)
    commits = repo_commits(p, live)
    n = len(p.get("repos") or [1])
    note(cv, 22, 432, f"C + Flutter   /   {commits} commits across {n} repos" if commits else "C + Flutter", 22, INK)
    save("smart-helmet", cv, w, h, f"{p['title']}: {p['desc']}")


def long_ride(p, live):
    import random
    w, h = 384, 328
    cv = canvas(w, h, (22, 22, 26), seed=141)
    d = ImageDraw.Draw(cv)
    rnd = random.Random(3)
    for _ in range(90):
        x, y, r = rnd.random() * px(w), rnd.random() * px(h * 0.7), rnd.choice([1, 1, 2, 2, 3])
        d.ellipse([x - r, y - r, x + r, y + r], fill=(240, 240, 235, rnd.randint(90, 230)))
    moon = C.tear(C.paper(54, 54, (244, 242, 236), seed=142), "tblr", amp=1.5, seed=143)
    m = Image.new("L", moon.size, 0)
    ImageDraw.Draw(m).ellipse([px(4), px(4), moon.width - px(4), moon.height - px(4)], fill=255)
    moon.putalpha(m)
    C.place(cv, moon, 318, 58, drop=False)
    planet = C.paper(360, 360, BLUE, seed=144)
    pm = Image.new("L", planet.size, 0)
    ImageDraw.Draw(pm).ellipse([px(4), px(4), planet.width - px(4), planet.height - px(4)], fill=255)
    planet.putalpha(pm)
    pcx, pcy = 330, 430
    C.place(cv, planet, pcx, pcy, drop=True)
    C.pen(cv, [(pcx + 156 * math.cos(a / 30), pcy + 156 * math.sin(a / 30)) for a in range(-80, -14)],
          width=2.4, color=WHITE, seed=145)
    k = 1.7
    bx, by = pcx + 178 * math.cos(-1.92), pcy + 178 * math.sin(-1.92) + 4
    for dx in (-13, 13):
        C.pen(cv, [(bx + dx * k + 7 * k * math.cos(t / 6), by - 7 * k + 7 * k * math.sin(t / 6)) for t in range(0, 40)],
              width=2.4, color=WHITE, seed=146 + dx)
    C.pen(cv, [(bx - 13 * k, by - 7 * k), (bx - 4 * k, by - 16 * k), (bx + 6 * k, by - 16 * k), (bx + 13 * k, by - 7 * k)], width=2.4, color=WHITE, seed=148)
    C.pen(cv, [(bx - 4 * k, by - 16 * k), (bx - 1 * k, by - 27 * k), (bx + 6 * k, by - 29 * k)], width=2.4, color=WHITE, seed=149)
    note(cv, bx + 30, by - 40, "me", 24, RED, angle=-10)
    C.text(cv, 18, 86, "LONG", "BrDisplayCond", 84, WHITE, spacing=-2)
    C.text(cv, 18, 154, "RIDE", "BrDisplayCond", 84, WHITE, spacing=-2)
    para(cv, 20, 186, p["desc"], "BrText", 14, 19, 200, fill=(214, 214, 210))
    note(cv, 236, 120, "one lap = one day", 22, RED, angle=-8)
    save("long-ride", cv, w, h, f"Long Ride: {p['desc']}")


def disciplines(p):
    w, h = 784, 328
    cv = canvas(w, h, (226, 226, 222), seed=151)
    bases = [((17, 17, 19), WHITE, (180, 180, 176)), (WHITE, INK, (90, 92, 98)),
             ((246, 236, 70), INK, (70, 66, 20)), (BLUE, WHITE, (210, 220, 255))]
    tw, th = 376, 152
    for i, (word, stack) in enumerate(p["disciplines"]):
        bg, fg, sub = bases[i]
        sc = C.paper(tw, th, bg, seed=160 + i)
        if i == 1:
            C.grid(sc)
        d = ImageDraw.Draw(sc)
        d.text((px(16), px(32)), stack, font=C.font("BrTextBold", 15), fill=sub + (255,), anchor="ls")
        d.text((px(12), px(th - 10)), word, font=C.font("BrDisplayCond", 118), fill=fg + (255,), anchor="ls")
        sc = C.tear(sc, "tblr", amp=3, seed=170 + i)
        cx = 10 + (i % 2) * (tw + 12) + tw / 2
        cy = 10 + (i // 2) * (th + 8) + th / 2
        C.place(cv, sc, cx, cy, angle=[-1.2, 1.4, 0.8, -1.0][i])
    save("disciplines", cv, w, h, "Disciplines: " + ", ".join(d[0] for d in p["disciplines"]))


def footer(p, live):
    w, h = 1184, 80
    cv = canvas(w, h, (226, 226, 222), seed=191)
    strip = C.paper(1100, 46, WHITE, seed=192)
    strip = C.tear(strip, "tblr", amp=2.5, seed=193)
    C.place(cv, strip, w / 2, h / 2, angle=-0.4)
    note(cv, 70, 52, f"cut, pasted and rebuilt every morning and night from live GitHub data. last run {day(live.get('updated'))}.", 26, INK)
    C.text(cv, w - 230, 50, "Anuvab Das, Kolkata", "BrTextBold", 15, INK)
    save("footer", cv, w, h, "Rebuilt every morning and night from live GitHub data.")


def main():
    profile = json.load(open(os.path.join(DATA, "profile.json")))
    live_path = os.path.join(DATA, "live.json")
    live = json.load(open(live_path)) if os.path.exists(live_path) else {}
    if "--offline" not in sys.argv:
        fetch_live(profile, live)
        json.dump(live, open(live_path, "w"), indent=2, sort_keys=True)
    only = [a for a in sys.argv[1:] if not a.startswith("--")]
    P = {q["id"]: q for q in profile["projects"]}
    cards = {"hero": lambda: hero(profile, live), "pulse": lambda: pulse(profile, live),
             "links": lambda: [link_card(l, i) for i, l in enumerate(profile["links"])],
             "hex-agent": lambda: hex_agent(P["hex-agent"], live),
             "hex-desktop": lambda: hex_desktop(P["hex-desktop"], live),
             "hideout": lambda: screenshot_card(P["hideout"], live, "hideout.png", "hideout", 200),
             "vantage": lambda: screenshot_card(P["vantage"], live, "vantage.png", "vantage", 210, flip=True),
             "smart-helmet": lambda: smart_helmet(P["smart-helmet"], live),
             "dataflow": lambda: dataflow(P["dataflow"], live),
             "long-ride": lambda: long_ride(P["long-ride"], live),
             "disciplines": lambda: disciplines(profile),
             "footer": lambda: footer(profile, live)}
    for name, fn in cards.items():
        if not only or name in only:
            fn()
            print("built", name)


if __name__ == "__main__":
    main()
