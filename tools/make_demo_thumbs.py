"""Draws 5 picture-like 16:9 demo thumbnails with plain Python (no image library, no download).

Output: nightshift/demo_assets/thumb-1.png … thumb-5.png  (used by "Load demo data" in test mode)
Run:    python tools/make_demo_thumbs.py
"""

import math
import random
import struct
import zlib
from pathlib import Path

W, H = 480, 270
OUT = Path(__file__).resolve().parent.parent / "nightshift" / "demo_assets"


# ---------------------------------------------------------------- tiny raster helpers
def canvas():
    return [[(0.0, 0.0, 0.0) for _ in range(W)] for _ in range(H)]


def mix(a, b, t):
    t = max(0.0, min(1.0, t))
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def gradient(px, stops, y0=0, y1=H):
    """Vertical gradient; stops = [(pos 0..1, (r,g,b)), ...]."""
    for y in range(y0, y1):
        t = (y - y0) / max(1, y1 - y0 - 1)
        for i in range(len(stops) - 1):
            (p0, c0), (p1, c1) = stops[i], stops[i + 1]
            if p0 <= t <= p1:
                c = mix(c0, c1, (t - p0) / max(1e-6, p1 - p0))
                break
        else:
            c = stops[-1][1]
        px[y] = [c] * W


def blend(px, x, y, c, a):
    if 0 <= x < W and 0 <= y < H and a > 0:
        px[y][x] = mix(px[y][x], c, a)


def disc(px, cx, cy, r, c, a=1.0, soft=1.5):
    for y in range(int(cy - r - 2), int(cy + r + 3)):
        for x in range(int(cx - r - 2), int(cx + r + 3)):
            d = math.hypot(x - cx, y - cy)
            blend(px, x, y, c, a * max(0.0, min(1.0, (r - d) / soft + 0.5)))


def glow(px, cx, cy, r, c, a=0.6):
    for y in range(max(0, int(cy - r)), min(H, int(cy + r))):
        for x in range(max(0, int(cx - r)), min(W, int(cx + r))):
            d = math.hypot(x - cx, y - cy) / r
            if d < 1:
                blend(px, x, y, c, a * (1 - d) ** 2)


def ridge(px, height, top, bottom):
    """Fill everything below height(x) with a vertical gradient (mountains, hills, waves)."""
    for x in range(W):
        h = int(height(x))
        for y in range(max(0, h), H):
            t = (y - h) / max(1, H - h)
            blend(px, x, y, mix(top, bottom, t), min(1.0, (y - height(x)) + 1))


def noise1d(seed, octaves=4):
    rnd = random.Random(seed)
    phases = [(rnd.uniform(0, 6.28), rnd.uniform(0.6, 1.4)) for _ in range(octaves)]
    return lambda x: sum(math.sin(x * 0.012 * (2 ** i) * f + p) / (2 ** i) for i, (p, f) in enumerate(phases))


def vignette(px, strength=0.45):
    for y in range(H):
        for x in range(W):
            d = math.hypot((x - W / 2) / (W / 2), (y - H / 2) / (H / 2)) / 1.414
            px[y][x] = mix(px[y][x], (0, 0, 0), strength * d ** 2.2)


def save(px, path):
    raw = b"".join(b"\0" + bytes(int(max(0, min(255, v))) for c in row for v in c) for row in px)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- scenes
def sunset():
    px = canvas()
    gradient(px, [(0, (40, 24, 74)), (0.45, (214, 92, 70)), (0.7, (245, 165, 36)), (1, (250, 210, 120))], 0, 170)
    glow(px, 300, 150, 160, (255, 200, 120), 0.55)
    disc(px, 300, 150, 34, (255, 236, 190))
    far, near = noise1d(1), noise1d(2)
    ridge(px, lambda x: 120 + 22 * far(x), (120, 62, 92), (70, 40, 70))
    ridge(px, lambda x: 150 + 18 * near(x + 300), (52, 30, 54), (30, 18, 34))
    # lake with reflection
    for y in range(185, H):
        for x in range(W):
            ry = 2 * 185 - y - 20
            src = px[max(0, min(184, ry))][x]
            ripple = 0.82 + 0.1 * math.sin(y * 1.3 + x * 0.05)
            px[y][x] = mix((22, 30, 58), src, 0.55 * ripple)
    vignette(px)
    return px


def night_city():
    px = canvas()
    gradient(px, [(0, (6, 10, 28)), (0.65, (18, 30, 70)), (1, (40, 60, 110))])
    rnd = random.Random(7)
    for _ in range(260):
        x, y, b = rnd.randrange(W), rnd.randrange(0, 180), rnd.uniform(0.3, 1)
        blend(px, x, y, (255, 255, 255), b)
        if b > 0.9:
            glow(px, x, y, 5, (200, 220, 255), 0.5)
    glow(px, 380, 60, 90, (120, 160, 255), 0.25)
    disc(px, 380, 60, 26, (240, 240, 225))
    disc(px, 392, 52, 24, (12, 18, 44))  # crescent
    for i in range(26):  # skyline
        bw, bh = rnd.randrange(14, 34), rnd.randrange(40, 120)
        bx = i * 19 - 10
        for y in range(H - bh, H):
            for x in range(bx, bx + bw):
                blend(px, x, y, (10, 14, 26), 1)
        for wy in range(H - bh + 6, H - 4, 9):  # lit windows
            for wx in range(bx + 4, bx + bw - 4, 7):
                if rnd.random() < 0.35:
                    for dy in range(3):
                        for dx in range(3):
                            blend(px, wx + dx, wy + dy, (245, 190, 90), 0.9)
    vignette(px, 0.35)
    return px


def ocean():
    px = canvas()
    gradient(px, [(0, (40, 120, 200)), (0.55, (120, 190, 235)), (1, (200, 230, 245))], 0, 140)
    glow(px, 110, 50, 70, (255, 250, 230), 0.7)
    disc(px, 110, 50, 20, (255, 252, 240))
    rnd = random.Random(3)
    for cx, cy, s in [(300, 40, 1.0), (390, 70, 0.7), (230, 85, 0.6)]:  # clouds
        for _ in range(9):
            disc(px, cx + rnd.uniform(-40, 40) * s, cy + rnd.uniform(-8, 8) * s, rnd.uniform(12, 22) * s, (250, 252, 255), 0.85, 6)
    gradient(px, [(0, (30, 110, 160)), (1, (12, 60, 110))], 140, 215)
    for y in range(140, 215):  # wave highlights
        for x in range(W):
            if math.sin(x * 0.09 + y * 0.8) > 0.93:
                blend(px, x, y, (220, 240, 255), 0.5)
    ridge(px, lambda x: 205 + 10 * math.sin(x * 0.02) + 6 * math.sin(x * 0.07), (232, 205, 150), (200, 170, 115))
    ridge(px, lambda x: 212 + 8 * math.sin(x * 0.02 + 0.4), (245, 250, 255), (232, 205, 150))
    ridge(px, lambda x: 216 + 8 * math.sin(x * 0.02 + 0.4), (232, 205, 150), (200, 170, 115))
    vignette(px, 0.3)
    return px


def hills():
    px = canvas()
    gradient(px, [(0, (110, 180, 230)), (1, (215, 236, 245))], 0, 170)
    glow(px, 400, 45, 80, (255, 245, 200), 0.6)
    disc(px, 400, 45, 18, (255, 248, 215))
    layers = [(110, 18, (120, 170, 150), (100, 150, 130), 11), (140, 20, (90, 160, 90), (60, 130, 70), 12),
              (175, 22, (70, 140, 60), (45, 105, 45), 13), (215, 18, (50, 115, 45), (30, 80, 30), 14)]
    for base, amp, top, bot, seed in layers:
        n = noise1d(seed, 3)
        ridge(px, lambda x, n=n, base=base, amp=amp: base + amp * n(x), top, bot)
    rnd = random.Random(5)
    for _ in range(40):  # little trees
        x, y = rnd.randrange(W), rnd.randrange(185, 260)
        for k in range(10):
            for dx in range(-k // 2, k // 2 + 1):
                blend(px, x + dx, y - 10 + k, (25, 70, 30), 1)
    vignette(px, 0.3)
    return px


def boss_arena():
    px = canvas()
    gradient(px, [(0, (14, 8, 22)), (0.6, (30, 14, 40)), (1, (10, 6, 16))])
    glow(px, 240, 110, 190, (245, 120, 36), 0.35)
    glow(px, 240, 110, 90, (56, 189, 248), 0.55)
    for ring, col in [(62, (56, 189, 248)), (48, (140, 220, 255)), (34, (245, 165, 36))]:
        for a in range(0, 720):
            t = math.radians(a / 2)
            for w in (0, 1, 2):
                blend(px, int(240 + (ring + w) * math.cos(t)), int(110 + (ring + w) * math.sin(t) * 0.9), col, 0.85)
    disc(px, 240, 110, 22, (230, 250, 255), 0.95, 4)
    for y in range(180, H):  # floor with perspective grid
        t = (y - 180) / (H - 180)
        for x in range(W):
            c = mix((24, 14, 34), (8, 6, 14), t)
            gx = (x - 240) / (0.2 + t * 2.2)
            if abs(gx % 40) < 1.2 or abs(((y - 180) ** 1.35) % 14) < 1.2:
                c = mix(c, (245, 165, 36), 0.35 * (1 - t * 0.6))
            px[y][x] = c
    rnd = random.Random(9)
    for _ in range(120):  # embers
        x, y = rnd.randrange(W), rnd.randrange(20, 200)
        blend(px, x, y, (255, 190, 90), rnd.uniform(0.3, 0.9))
    for sx in (90, 390):  # pillars
        for y in range(60, 200):
            for x in range(sx - 14, sx + 14):
                blend(px, x, y, (16, 10, 24), 0.95)
    vignette(px, 0.5)
    return px


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for i, fn in enumerate([sunset, night_city, ocean, hills, boss_arena], 1):
        save(fn(), OUT / f"thumb-{i}.png")
        print("wrote", OUT / f"thumb-{i}.png")
