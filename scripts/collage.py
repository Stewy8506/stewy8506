"""Tiny mixed-media toolkit: paper, torn edges, tape, photocopy, brush and pen.

Everything is drawn at scale S (2x) and composited with Pillow. Vector marks
(brush strokes, scribbles, arrows) are rendered through cairosvg so they stay
smooth, then roughened with a grain mask so they read as paint, not vectors.
"""
import io, math, os, random

import cairosvg
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

S = 2
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS = os.path.join(ROOT, "fonts")

INK = (17, 17, 19)
BLUE = (43, 89, 255)
RED = (255, 59, 31)
WHITE = (250, 250, 247)


def px(v):
    return int(round(v * S))


def font(name, size):
    return ImageFont.truetype(os.path.join(FONTS, name + ".ttf"), px(size))

# ---------------------------------------------------------------- paper

def _noise(w, h, rnd, scale=1.0, blur=0):
    a = rnd.normal(0, 1, (h, w)).astype(np.float32)
    img = Image.fromarray(np.clip(a * 40 * scale + 128, 0, 255).astype(np.uint8), "L")
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    return np.asarray(img).astype(np.float32) - 128


def paper(w, h, base=(244, 244, 240), seed=1, grain=1.0, mottle=1.0):
    W, H = px(w), px(h)
    rnd = np.random.default_rng(seed)
    arr = np.zeros((H, W, 3), np.float32) + np.array(base, np.float32)
    fine = _noise(W, H, rnd, 0.16 * grain)
    soft = _noise(W // 8 + 1, H // 8 + 1, rnd, 1.0, blur=3)
    soft = np.asarray(Image.fromarray((soft + 128).clip(0, 255).astype(np.uint8)).resize((W, H), Image.BICUBIC)).astype(np.float32) - 128
    arr += fine[..., None] + soft[..., None] * 0.09 * mottle
    img = Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGB").convert("RGBA")
    # a few paper fibres
    d = ImageDraw.Draw(img)
    r = random.Random(seed)
    for _ in range(int(w * h / 9000)):
        x, y = r.random() * W, r.random() * H
        ang, ln = r.random() * math.pi, r.uniform(4, 14) * S
        c = tuple(int(v * r.uniform(0.93, 0.98)) for v in base) + (90,)
        d.line([(x, y), (x + math.cos(ang) * ln, y + math.sin(ang) * ln)], fill=c, width=1)
    return img


def grid(img, step=22, color=(110, 130, 170), alpha=40, major=5):
    d = ImageDraw.Draw(img)
    W, H = img.size
    st = px(step)
    for i, x in enumerate(range(0, W, st)):
        d.line([(x, 0), (x, H)], fill=color + (alpha if i % major else alpha + 40,), width=1 if i % major else 2)
    for i, y in enumerate(range(0, H, st)):
        d.line([(0, y), (W, y)], fill=color + (alpha if i % major else alpha + 40,), width=1 if i % major else 2)
    return img

# ---------------------------------------------------------------- torn edges

def _edge(p0, p1, rnd, amp, step):
    (x0, y0), (x1, y1) = p0, p1
    n = max(int(math.hypot(x1 - x0, y1 - y0) / step), 2)
    nx, ny = -(y1 - y0), (x1 - x0)
    ln = math.hypot(nx, ny) or 1
    nx, ny = nx / ln, ny / ln
    pts, off = [], 0.0
    for i in range(n):
        t = i / n
        off = off * 0.82 + rnd.uniform(-amp, amp) * 0.45
        j = off + rnd.uniform(-amp, amp) * 0.22
        pts.append((x0 + (x1 - x0) * t + nx * j, y0 + (y1 - y0) * t + ny * j))
    return pts


def torn_mask(size, sides="tblr", amp=5, seed=3, inset=None):
    """sides: which edges are torn (t, b, l, r). Returns (mask, fibre_mask)."""
    W, H = size
    rnd = random.Random(seed)
    a = px(amp)
    i = px(inset if inset is not None else amp + 2)
    corners = [(i, i), (W - i, i), (W - i, H - i), (i, H - i)]
    keys = ["t", "r", "b", "l"]
    poly = []
    for k, (p0, p1) in zip(keys, zip(corners, corners[1:] + corners[:1])):
        poly += _edge(p0, p1, rnd, a, px(3)) if k in sides else [p0]
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).polygon(poly, fill=255)
    # the white fibrous core that shows where paper is torn
    fib = m.filter(ImageFilter.MaxFilter(7 if S == 2 else 3))
    poly2 = []
    rnd2 = random.Random(seed + 99)
    for k, (p0, p1) in zip(keys, zip(corners, corners[1:] + corners[:1])):
        poly2 += _edge(p0, p1, rnd2, a * 1.6, px(2)) if k in sides else [p0]
    m2 = Image.new("L", size, 0)
    ImageDraw.Draw(m2).polygon(poly2, fill=255)
    fib = ImageChops.lighter(fib, m2)
    flat = Image.new("L", size, 0)
    ImageDraw.Draw(flat).rectangle([i, i, W - i, H - i], fill=255)
    keep = ImageChops.multiply(fib, flat) if not sides else fib
    return m, keep


def tear(img, sides="tblr", amp=5, seed=3, fibre=(252, 252, 249)):
    """Tear an RGBA image: jagged alpha plus a white fibre rim."""
    m, fib = torn_mask(img.size, sides, amp, seed)
    out = Image.new("RGBA", img.size, fibre + (0,))
    rim = Image.new("RGBA", img.size, fibre + (255,))
    out.paste(rim, (0, 0), fib)
    body = img.copy()
    body.putalpha(ImageChops.multiply(img.getchannel("A"), m))
    out.alpha_composite(body)
    return out


def shadow(img, blur=6, offset=(3, 5), alpha=0.32):
    a = img.getchannel("A").point(lambda v: int(v * alpha))
    sh = Image.new("RGBA", (img.width + px(40), img.height + px(40)), (0, 0, 0, 0))
    blk = Image.new("RGBA", img.size, (20, 20, 25, 255))
    blk.putalpha(a)
    sh.paste(blk, (px(20) + px(offset[0]), px(20) + px(offset[1])), blk)
    sh = sh.filter(ImageFilter.GaussianBlur(px(blur)))
    sh.alpha_composite(img, (px(20), px(20)))
    return sh


def place(canvas, img, x, y, angle=0.0, drop=True, anchor="center"):
    """Paste img (RGBA) onto canvas at card coords (1x). Rotates, adds shadow."""
    piece = shadow(img) if drop else img
    if angle:
        piece = piece.rotate(angle, resample=Image.BICUBIC, expand=True)
    if anchor == "center":
        cx, cy = px(x) - piece.width // 2, px(y) - piece.height // 2
    else:
        cx, cy = px(x), px(y)
    canvas.alpha_composite(piece, (int(cx), int(cy))) if 0 <= cx and 0 <= cy and cx + piece.width <= canvas.width and cy + piece.height <= canvas.height else _paste_clipped(canvas, piece, int(cx), int(cy))


def _paste_clipped(canvas, piece, x, y):
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    layer.paste(piece, (x, y), piece)
    canvas.alpha_composite(layer)


def tape(w, h, seed=5, color=(232, 226, 205), alpha=170):
    W, H = px(w), px(h)
    t = paper(w, h, color, seed=seed, grain=0.6, mottle=0.4)
    m, _ = torn_mask((W, H), sides="lr", amp=2.2, seed=seed, inset=2)
    t.putalpha(m.point(lambda v: v * alpha // 255))
    return t

# ---------------------------------------------------------------- image looks

def photocopy(img, contrast=1.6, tint=None):
    g = ImageOps.grayscale(img.convert("RGB"))
    g = ImageEnhance.Contrast(g).enhance(contrast)
    arr = np.asarray(g).astype(np.float32)
    arr += np.random.default_rng(4).normal(0, 10, arr.shape)
    g = Image.fromarray(arr.clip(0, 255).astype(np.uint8))
    out = ImageOps.colorize(g, black=tint or INK, white=(246, 246, 242)) if tint else g.convert("RGB")
    return out.convert("RGBA")


def halftone(img, cell=5, color=INK, bg=(246, 246, 242)):
    g = ImageOps.grayscale(img.convert("RGB"))
    g = ImageEnhance.Contrast(g).enhance(1.4)
    W, H = g.size
    out = Image.new("RGBA", (W, H), bg + (255,))
    d = ImageDraw.Draw(out)
    c = px(cell)
    small = g.resize((max(W // c, 1), max(H // c, 1)), Image.BILINEAR)
    for j in range(small.height):
        for i in range(small.width):
            v = small.getpixel((i, j)) / 255
            r = (1 - v) * c * 0.72
            if r > 0.4:
                cx, cy = i * c + c / 2, j * c + c / 2
                d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color + (255,))
    return out


def fit_image(img, w, h):
    """Cover-crop img to w x h (1x units), returns RGBA at scale."""
    W, H = px(w), px(h)
    return ImageOps.fit(img.convert("RGBA"), (W, H), Image.LANCZOS, centering=(0.5, 0.0))

# ---------------------------------------------------------------- marks

def _svg_layer(size, body):
    W, H = size
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">{body}</svg>'
    return Image.open(io.BytesIO(cairosvg.svg2png(bytestring=svg.encode()))).convert("RGBA")


def _grit(layer, seed, keep=0.82, blur=0.6, streak=1):
    rnd = np.random.default_rng(seed)
    a = np.asarray(layer.getchannel("A")).astype(np.float32)
    H, W = a.shape
    n = rnd.random((max(H // (2 if streak == 1 else 1), 1), max(W // streak, 1))).astype(np.float32)
    n = np.asarray(Image.fromarray((n * 255).astype(np.uint8)).resize((W, H), Image.BICUBIC)
                   .filter(ImageFilter.GaussianBlur(blur))).astype(np.float32) / 255
    a = a * np.clip((n - (1 - keep)) * 3.2, 0, 1)
    layer.putalpha(Image.fromarray(a.clip(0, 255).astype(np.uint8)))
    return layer


def _path(points):
    d = f"M{points[0][0]:.1f} {points[0][1]:.1f}"
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        d += f" Q{x0:.1f} {y0:.1f} {(x0+x1)/2:.1f} {(y0+y1)/2:.1f}"
    return d + f" L{points[-1][0]:.1f} {points[-1][1]:.1f}"


def brush(canvas, pts, width=26, color=BLUE, seed=11, opacity=0.92):
    """Dry-brush stroke through pts (1x coords)."""
    rnd = random.Random(seed)
    P = [(px(x), px(y)) for x, y in pts]
    body = ""
    for k in range(9):
        off = rnd.uniform(-0.4, 0.4) * px(width)
        sw = px(width) * rnd.uniform(0.25, 0.5)
        q = [(x + off * 0.3 + rnd.uniform(-2, 2), y + off) for x, y in P]
        # bristles run out before the end
        q = q[: max(2, len(q) - (k % 3))] if len(q) > 3 else q
        body += (f'<path d="{_path(q)}" fill="none" stroke="rgb{color}" stroke-width="{sw:.1f}" '
                 f'stroke-linecap="round" stroke-linejoin="round" opacity="{rnd.uniform(.55,.95):.2f}"/>')
    layer = _grit(_svg_layer(canvas.size, body), seed, keep=0.94, blur=0.35, streak=90)
    layer.putalpha(layer.getchannel("A").point(lambda v: int(v * opacity)))
    canvas.alpha_composite(layer)


def pen(canvas, pts, width=2.6, color=RED, seed=2, closed=False, wobble=1.4):
    rnd = random.Random(seed)
    P = [(px(x + rnd.uniform(-wobble, wobble)), px(y + rnd.uniform(-wobble, wobble))) for x, y in pts]
    if closed:
        P.append(P[0])
    body = (f'<path d="{_path(P)}" fill="none" stroke="rgb{color}" stroke-width="{px(width):.1f}" '
            f'stroke-linecap="round" stroke-linejoin="round"/>')
    canvas.alpha_composite(_grit(_svg_layer(canvas.size, body), seed, keep=0.97, blur=0.4))


def loop_scribble(cx, cy, rx, ry, turns=2.3, seed=1, tilt=-8):
    rnd = random.Random(seed)
    pts, n = [], int(turns * 28)
    for i in range(n + 1):
        a = i / 28 * 2 * math.pi
        k = 1 + rnd.uniform(-0.06, 0.06) + i / n * 0.12
        x, y = math.cos(a) * rx * k, math.sin(a) * ry * k
        t = math.radians(tilt)
        pts.append((cx + x * math.cos(t) - y * math.sin(t), cy + x * math.sin(t) + y * math.cos(t)))
    return pts


def zigzag(x0, y0, x1, n=7, h=10, seed=1):
    rnd = random.Random(seed)
    return [(x0 + (x1 - x0) * i / n, y0 + (h if i % 2 else -h) * rnd.uniform(.7, 1.1)) for i in range(n + 1)]


def spiral(cx, cy, r, turns=3.2):
    n = int(turns * 30)
    return [(cx + math.cos(i / 30 * 2 * math.pi) * r * i / n, cy + math.sin(i / 30 * 2 * math.pi) * r * i / n)
            for i in range(n + 1)]


def arrow(canvas, p0, ctrl, p1, color=RED, seed=4, width=2.6, head=12):
    pts = [p0]
    for i in range(1, 20):
        t = i / 20
        x = (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * ctrl[0] + t ** 2 * p1[0]
        y = (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * ctrl[1] + t ** 2 * p1[1]
        pts.append((x, y))
    pts.append(p1)
    pen(canvas, pts, width, color, seed, wobble=0.6)
    a = math.atan2(p1[1] - pts[-3][1], p1[0] - pts[-3][0])
    for s in (-0.5, 0.5):
        pen(canvas, [p1, (p1[0] - head * math.cos(a + s), p1[1] - head * math.sin(a + s))], width, color, seed + 7, wobble=0.3)

# ---------------------------------------------------------------- type

def text(canvas, x, y, s, face, size, fill=INK, angle=0.0, anchor="ls", spacing=0, alpha=255):
    f = font(face, size)
    if spacing:
        # manual tracking, one glyph at a time
        w = sum(f.getlength(c) for c in s) + px(spacing) * (len(s) - 1)
    else:
        w = f.getlength(s)
    asc, desc = f.getmetrics()
    lay = Image.new("RGBA", (int(w + px(40)), int(asc + desc + px(40))), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    ox, oy = px(20), px(20) + asc
    if spacing:
        cx = ox
        for c in s:
            d.text((cx, oy), c, font=f, fill=fill + (alpha,), anchor="ls")
            cx += f.getlength(c) + px(spacing)
    else:
        d.text((ox, oy), s, font=f, fill=fill + (alpha,), anchor="ls")
    if angle:
        cx0, cy0 = px(x) + w / 2, px(y) - px(size) * 0.35
        rot = lay.rotate(angle, resample=Image.BICUBIC, expand=True)
        _paste_clipped(canvas, rot, int(cx0 - rot.width / 2), int(cy0 - rot.height / 2 + (asc / 2 - asc + px(size) * 0.35) * 0))
    else:
        _paste_clipped(canvas, lay, int(px(x) - ox), int(px(y) - oy))
    return w / S


def text_width(s, face, size, spacing=0):
    f = font(face, size)
    return (f.getlength(s) + px(spacing) * (len(s) - 1 if spacing else 0)) / S


def label(s, face, size, fg=INK, bg=WHITE, pad=(10, 6), seed=9, sides="lr"):
    """A strip of paper with words on it, torn at the ends."""
    w = text_width(s, face, size) + pad[0] * 2
    f = font(face, size)
    asc, desc = f.getmetrics()
    h = (asc + desc) / S + pad[1] * 2
    strip = paper(w, h, bg, seed=seed, grain=0.7)
    ImageDraw.Draw(strip).text((px(pad[0]), px(pad[1]) + asc), s, font=f, fill=fg + (255,), anchor="ls")
    return tear(strip, sides, amp=2.4, seed=seed)

# ---------------------------------------------------------------- output

def finish(canvas, grain=0.5):
    """Global grain so every layer sits in the same printed world."""
    rgb = canvas.convert("RGB")
    arr = np.asarray(rgb).astype(np.float32)
    arr += np.random.default_rng(77).normal(0, 4 * grain, arr.shape[:2])[..., None]
    return Image.fromarray(arr.clip(0, 255).astype(np.uint8))
