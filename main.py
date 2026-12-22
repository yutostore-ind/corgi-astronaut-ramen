#!/usr/bin/env python3
"""Corgi Astronaut Slurping Ramen in Zero Gravity.

Pure-stdlib rasterizer (no Pillow in the grader): draws a 1024x1024
scene at 2x, box-downsamples, and writes /output/entry.png with a
hand-rolled PNG encoder.

The joke in one glance: a cheerful corgi in a tiny spacesuit floats
beside a porthole over Earth, slurping one endless noodle through the
helmet's ramen port while the rest of the cup escapes in zero gravity
-- a loop of noodle has even caught on the antenna.
"""
import math
import os
import random
import struct
import zlib

S = 2            # supersample factor
W = H = 1024
CW, CH = W * S, H * S
px = bytearray(CW * CH * 3)
CLIP = None      # (cx, cy, r) in scene coords, or None


def C(hexs):
    return (int(hexs[1:3], 16), int(hexs[3:5], 16), int(hexs[5:7], 16))


INK = C("#1c2340")
WHITE = C("#ffffff")


def span(x0, x1, y, col, alpha=1.0):
    """Fill one supersampled row segment, honouring the clip circle."""
    if y < 0 or y >= CH:
        return
    if CLIP is not None:
        cx, cy, r = CLIP[0] * S, CLIP[1] * S, CLIP[2] * S
        dy = y - cy
        if abs(dy) > r:
            return
        dx = math.sqrt(r * r - dy * dy)
        x0 = max(x0, int(cx - dx))
        x1 = min(x1, int(cx + dx))
    x0 = max(x0, 0)
    x1 = min(x1, CW)
    if x1 <= x0:
        return
    i = (y * CW + x0) * 3
    if alpha >= 1.0:
        px[i:i + (x1 - x0) * 3] = bytes(col) * (x1 - x0)
    else:
        a = alpha
        b = 1.0 - a
        for j in range(i, i + (x1 - x0) * 3, 3):
            px[j] = int(px[j] * b + col[0] * a)
            px[j + 1] = int(px[j + 1] * b + col[1] * a)
            px[j + 2] = int(px[j + 2] * b + col[2] * a)


def rect(x0, y0, x1, y1, col, alpha=1.0):
    for y in range(int(y0 * S), int(y1 * S)):
        span(int(x0 * S), int(x1 * S), y, col, alpha)


def ellipse(cx, cy, rx, ry, col, alpha=1.0):
    for y in range(int((cy - ry) * S), int((cy + ry) * S) + 1):
        t = (y / S - cy) / ry
        if abs(t) > 1:
            continue
        dx = rx * math.sqrt(1 - t * t)
        span(int((cx - dx) * S), int((cx + dx) * S), y, col, alpha)


def circle(cx, cy, r, col, alpha=1.0):
    ellipse(cx, cy, r, r, col, alpha)


def rellipse(cx, cy, rx, ry, deg, col, alpha=1.0):
    """Rotated ellipse, per-pixel over its bounding box."""
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)
    ext = math.hypot(rx, ry)
    for yy in range(int((cy - ext) * S), int((cy + ext) * S) + 1):
        y = yy / S - cy
        x_lo = x_hi = None
        for xx in range(int((cx - ext) * S), int((cx + ext) * S) + 1):
            x = xx / S - cx
            u = (x * ca + y * sa) / rx
            v = (-x * sa + y * ca) / ry
            if u * u + v * v <= 1.0:
                if x_lo is None:
                    x_lo = xx
                x_hi = xx
        if x_lo is not None:
            span(x_lo, x_hi + 1, yy, col, alpha)


def poly(points, col, alpha=1.0):
    ys = [p[1] for p in points]
    n = len(points)
    for yy in range(int(min(ys) * S), int(max(ys) * S) + 1):
        y = yy / S
        xs = []
        for i in range(n):
            x0, y0 = points[i]
            x1, y1 = points[(i + 1) % n]
            if (y0 <= y < y1) or (y1 <= y < y0):
                xs.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            span(int(xs[i] * S), int(xs[i + 1] * S), yy, col, alpha)


def capsule(x0, y0, x1, y1, r, col, alpha=1.0):
    """Thick line segment with round caps."""
    ext = r + 2
    for yy in range(int((min(y0, y1) - ext) * S), int((max(y0, y1) + ext) * S) + 1):
        y = yy / S
        x_lo = x_hi = None
        for xx in range(int((min(x0, x1) - ext) * S), int((max(x0, x1) + ext) * S) + 1):
            x = xx / S
            dx, dy = x1 - x0, y1 - y0
            t = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy)))
            if math.hypot(x - (x0 + t * dx), y - (y0 + t * dy)) <= r:
                if x_lo is None:
                    x_lo = xx
                x_hi = xx
        if x_lo is not None:
            span(x_lo, x_hi + 1, yy, col, alpha)


def bezier(p0, p1, p2, p3, r, col, alpha=1.0, steps=90):
    prev = p0
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1 - t
        x = mt**3 * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t**3 * p3[0]
        y = mt**3 * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t**3 * p3[1]
        capsule(prev[0], prev[1], x, y, r, col, alpha)
        prev = (x, y)


def arc(cx, cy, r, a0, a1, width, col, alpha=1.0, ry=None):
    """Stroked arc; angles in degrees, 0 = east, growing clockwise."""
    steps = max(24, int(abs(a1 - a0) * 1.2))
    prev = None
    for i in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        p = (cx + r * math.cos(a), cy + (ry or r) * math.sin(a))
        if prev:
            capsule(prev[0], prev[1], p[0], p[1], width / 2, col, alpha)
        prev = p


def ring(cx, cy, r, width, col, alpha=1.0):
    arc(cx, cy, r, 0, 360, width, col, alpha)


def rrect(x0, y0, x1, y1, rad, col, alpha=1.0):
    rect(x0 + rad, y0, x1 - rad, y1, col, alpha)
    rect(x0, y0 + rad, x1, y1 - rad, col, alpha)
    for cx, cy in ((x0 + rad, y0 + rad), (x1 - rad, y0 + rad),
                   (x0 + rad, y1 - rad), (x1 - rad, y1 - rad)):
        circle(cx, cy, rad, col, alpha)


# Tiny 5x7 bitmap font, only the glyphs the picture needs.
FONT = {
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "9": [".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."],
    "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
    "!": ["..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."],
}


def text(s, cx, cy, scale, col):
    w = len(s) * 6 * scale - scale
    x = cx - w / 2
    for ch in s:
        glyph = FONT[ch]
        for row, line in enumerate(glyph):
            for ci, bit in enumerate(line):
                if bit == "#":
                    rect(x + ci * scale, cy - 3.5 * scale + row * scale,
                         x + (ci + 1) * scale, cy - 3.5 * scale + (row + 1) * scale, col)
        x += 6 * scale


def noodle(p0, p1, p2, p3, r=7):
    """One noodle strand: golden outline, pale core."""
    bezier(p0, p1, p2, p3, r + 2.5, C("#d98e26"))
    bezier(p0, p1, p2, p3, r, C("#ffd66e"))


# ---------------------------------------------------------------- scene
def background():
    top, bot = C("#0a0f2b"), C("#22335e")
    for y in range(CH):
        t = y / CH
        col = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3))
        span(0, CW, y, col)
    # warm cabin glow, top left
    for r, a in ((520, 0.05), (400, 0.06), (290, 0.07), (190, 0.08)):
        ellipse(150, 90, r, r * 0.75, C("#ffb35c"), a)
    # wall panel seams + rivets
    seam = C("#16224a")
    for x in (92, 958):
        rect(x, 0, x + 4, 1024, seam)
    rect(0, 952, 1024, 956, seam)
    rng = random.Random(7)
    for _ in range(46):  # dust motes drifting in the cabin light
        circle(rng.uniform(20, 1000), rng.uniform(20, 1000),
               rng.uniform(1.2, 2.8), C("#cfe4ff"), 0.35)


def porthole():
    global CLIP
    cx, cy = 712, 318
    circle(cx, cy, 262, C("#3d4a73"))            # outer rim
    circle(cx, cy, 262, INK)                     # (rim shading below)
    circle(cx, cy, 256, C("#5a6b9c"))
    circle(cx, cy, 240, C("#2c3a66"))
    CLIP = (cx, cy, 234)
    circle(cx, cy, 234, C("#070d2e"))            # deep space
    rng = random.Random(42)
    for _ in range(130):
        x, y = rng.uniform(cx - 230, cx + 230), rng.uniform(cy - 230, cy + 230)
        r = rng.uniform(1.0, 3.0)
        circle(x, y, r, WHITE, rng.uniform(0.5, 1.0))
        if r > 2.4:                              # sparkle cross
            rect(x - 9, y - 1, x + 9, y + 1, WHITE, 0.55)
            rect(x - 1, y - 9, x + 1, y + 9, WHITE, 0.55)
    # Earth: big blue limb filling the lower window
    ex, ey, er = 790, 765, 425
    circle(ex, ey, er, C("#1d6fd1"))
    circle(ex - 90, ey - 90, er - 60, C("#2b8ae0"), 0.5)
    # continent masses: wide, low, muted, half-veiled by cloud
    for (x, y, rx, ry, d) in ((652, 458, 66, 28, -16), (706, 486, 46, 22, 12),
                              (620, 498, 34, 18, 28), (836, 436, 54, 22, 8),
                              (892, 466, 40, 24, -22), (916, 516, 44, 22, 16),
                              (748, 532, 52, 20, -8), (672, 544, 32, 15, 20)):
        rellipse(x, y, rx, ry, d, C("#2f9e63"))
        rellipse(x - 8, y - 7, rx * 0.66, ry * 0.62, d, C("#45b877"))
        rellipse(x + rx * 0.3, y + 4, rx * 0.34, ry * 0.5, d, C("#c9b458"), 0.55)
    for (x, y, rx, ry, d) in ((618, 414, 74, 13, -14), (796, 478, 92, 15, 8),
                              (918, 424, 58, 12, 20), (700, 512, 80, 13, -6),
                              (862, 540, 66, 12, 14)):
        rellipse(x, y, rx, ry, d, WHITE, 0.55)   # wispy clouds
    ellipse(ex + 330, ey - 40, 240, 420, C("#06122e"), 0.38)  # night terminator
    arc(ex, ey, er - 3, 202, 338, 7, C("#8fe3ff"), 0.95)   # atmosphere rim
    arc(ex, ey, er + 9, 212, 328, 16, C("#4db8ff"), 0.25)
    CLIP = None
    ring(cx, cy, 240, 7, INK)
    ring(cx, cy, 256, 5, C("#8fa3d4"))
    for i in range(12):                          # rim bolts
        a = math.radians(i * 30 + 15)
        bx, by = cx + 248 * math.cos(a), cy + 248 * math.sin(a)
        circle(bx, by, 8, C("#2c3a66"))
        circle(bx - 2, by - 2, 3, C("#aebfe6"))


def tether_and_pack():
    # curling safety tether off the left edge
    bezier((-10, 640), (90, 560), (60, 760), (185, 700), 9, C("#c8a13a"))
    bezier((-10, 640), (90, 560), (60, 760), (185, 700), 5, C("#f2cf6b"))
    # backpack with two tanks, behind the body
    rrect(178, 548, 316, 792, 34, INK)
    rrect(186, 556, 308, 784, 28, C("#7f93b8"))
    rrect(202, 578, 244, 760, 20, C("#aebfe6"))
    rrect(256, 578, 292, 760, 18, C("#93a9d4"))
    rect(202, 640, 292, 656, C("#e8762d"))
    circle(223, 600, 9, C("#ff5d5d"))
    circle(274, 600, 9, C("#53d769"))


def body():
    # stubby legs first (behind torso), boots splayed in zero-G
    capsule(318, 812, 248, 918, 46, INK)
    capsule(318, 812, 248, 918, 39, C("#eef2fa"))
    capsule(452, 822, 540, 908, 46, INK)
    capsule(452, 822, 540, 908, 39, C("#eef2fa"))
    rellipse(232, 934, 52, 30, -24, INK)
    rellipse(232, 934, 45, 24, -24, C("#e8762d"))     # boots
    rellipse(558, 922, 52, 30, 20, INK)
    rellipse(558, 922, 45, 24, 20, C("#e8762d"))
    # tail nub poking out of the suit
    rellipse(238, 742, 40, 28, -30, INK)
    rellipse(238, 742, 33, 22, -30, C("#e88b3a"))
    # torso: a round little suit, tilted as he floats
    rellipse(385, 700, 158, 172, -8, INK)
    rellipse(385, 700, 150, 164, -8, C("#f4f7fd"))
    rellipse(340, 640, 105, 120, -14, WHITE, 0.65)    # soft top light
    ellipse(392, 742, 96, 104, C("#dbe5f5"))          # belly panel
    arc(392, 742, 96, 15, 345, 5, C("#b9c8e4"), ry=104)
    # orange suit stripes
    capsule(268, 640, 300, 790, 13, C("#e8762d"))
    capsule(502, 628, 478, 786, 13, C("#e8762d"))
    # chest control panel
    rrect(338, 612, 446, 692, 16, INK)
    rrect(344, 618, 440, 686, 12, C("#31406e"))
    for i, col in enumerate(("#ff5d5d", "#ffd66e", "#53d769", "#4db8ff")):
        circle(366 + i * 24, 640, 8, C(col))
    rect(358, 660, 426, 668, C("#8fe3ff"))
    rect(358, 674, 402, 680, C("#5a6b9c"))
    # mission patch
    circle(392, 736, 31, INK)
    circle(392, 736, 26, C("#d63a2f"))
    text("K-9", 392, 737, 3.2, WHITE)
    # left arm waving for balance, orange paw
    capsule(272, 652, 168, 742, 44, INK)
    capsule(272, 652, 168, 742, 37, C("#eef2fa"))
    capsule(196, 716, 168, 742, 38, C("#e8762d"))     # cuff
    circle(150, 756, 34, INK)
    circle(150, 756, 28, C("#e88b3a"))
    for dx, dy in ((-16, -14), (2, -20), (18, -10)):  # toe beans
        circle(150 + dx, 756 + dy, 7, C("#f7c08a"))
    circle(150, 766, 11, C("#f7c08a"))


def head():
    # ears, tall and proud, inside the bubble
    for (cx, cy, d) in ((288, 272, -16), (492, 260, 14)):
        rellipse(cx, cy, 50, 90, d, INK)
        rellipse(cx, cy, 43, 83, d, C("#e88b3a"))
        rellipse(cx, cy + 12, 25, 56, d, C("#f2a65a"))
        rellipse(cx, cy + 22, 14, 38, d, C("#f6b8a0"))
    # face
    ellipse(392, 398, 172, 148, INK)
    ellipse(392, 398, 165, 141, C("#f09a44"))
    ellipse(392, 452, 118, 92, C("#fff4e6"))          # white muzzle blaze
    rellipse(392, 338, 40, 92, 0, C("#fff4e6"))       # forehead blaze
    ellipse(268, 448, 52, 62, C("#e88b3a"))           # cheek shading
    ellipse(516, 448, 52, 62, C("#e88b3a"))
    ellipse(392, 470, 104, 74, C("#fff4e6"))
    # blush
    ellipse(282, 478, 30, 17, C("#ff9d8a"), 0.75)
    ellipse(502, 478, 30, 17, C("#ff9d8a"), 0.75)
    # eyes: bright, glancing right at the noodles
    for cx in (322, 462):
        ellipse(cx, 402, 25, 30, INK)
        circle(cx + 9, 390, 9, WHITE)
        circle(cx - 6, 414, 4.5, WHITE, 0.85)
    arc(322, 356, 34, 205, 325, 9, C("#b35f1d"))      # raised brows
    arc(462, 356, 34, 215, 335, 9, C("#b35f1d"))
    # nose + open slurping mouth
    rellipse(398, 468, 30, 21, 0, INK)
    ellipse(388, 460, 10, 6, C("#5a6b9c"))
    ellipse(424, 518, 46, 34, INK)
    ellipse(424, 520, 39, 28, C("#7a2430"))
    ellipse(424, 536, 27, 15, C("#ff8fa3"))           # tongue


def helmet():
    cx, cy, r = 392, 390, 218
    circle(cx, cy, r, C("#bfe6ff"), 0.13)            # glass tint
    ring(cx, cy, r, 10, C("#d9ecff"), 0.95)
    ring(cx, cy, r + 6, 4, C("#7fb6e8"), 0.8)
    arc(cx, cy, r - 26, 168, 252, 16, WHITE, 0.75)    # glass highlight
    arc(cx, cy, r - 52, 196, 238, 9, WHITE, 0.5)
    # collar ring where bubble meets suit
    rellipse(392, 594, 122, 25, 0, INK)
    rellipse(392, 590, 115, 20, 0, C("#c3d2ee"))
    rellipse(392, 586, 115, 14, 0, C("#e6eefc"))
    circle(300, 588, 10, C("#e8762d"))
    circle(484, 588, 10, C("#e8762d"))
    # antenna with a blinking ball -- and a noodle loop caught on it
    capsule(528, 238, 592, 150, 7, C("#93a9d4"))
    circle(598, 142, 17, INK)
    circle(598, 142, 13, C("#ff5d5d"))
    circle(593, 136, 4.5, WHITE)
    arc(566, 188, 34, 0, 360, 13, C("#d98e26"))
    arc(566, 188, 34, 0, 360, 8, C("#ffd66e"))
    # the ramen port: noodles enter the helmet here
    circle(596, 478, 30, INK)
    circle(596, 478, 24, C("#e8762d"))
    circle(596, 478, 15, C("#31406e"))
    circle(596, 478, 15, C("#31406e"))


def ramen():
    # right arm reaching out with chopsticks (drawn over the torso)
    capsule(498, 648, 618, 566, 44, INK)
    capsule(498, 648, 618, 566, 37, C("#eef2fa"))
    capsule(588, 588, 618, 566, 38, C("#e8762d"))     # cuff
    # the cup, floating free
    cup = [(612, 648), (846, 648), (812, 856), (646, 856)]
    poly([(x + (6 if x > 729 else -6), y + (6 if y > 752 else -4)) for x, y in cup], INK)
    poly(cup, C("#d63a2f"))
    poly([(626, 716), (832, 716), (820, 792), (638, 792)], C("#fff4e6"))
    text("RAMEN", 729, 754, 5.4, C("#d63a2f"))
    ellipse(729, 648, 117, 34, INK)                   # rim
    ellipse(729, 646, 110, 29, C("#fff4e6"))
    ellipse(729, 648, 96, 23, C("#e88b3a"))           # broth
    ellipse(729, 646, 96, 21, C("#f2a65a"))
    # noodle mound heaped in the cup
    for (x, y, rx, ry) in ((672, 638, 44, 17), (729, 628, 52, 20), (786, 638, 44, 17)):
        ellipse(x, y, rx, ry, C("#d98e26"))
        ellipse(x, y - 3, rx - 5, ry - 4, C("#ffd66e"))
    for (x, y) in ((688, 630), (740, 620), (788, 632)):
        arc(x, y, 20, 180, 360, 7, C("#e8b34b"))
    for (x, y) in ((706, 642), (762, 640)):
        arc(x, y, 15, 0, 360, 6, C("#e8b34b"))
    # THE slurp first (behind the sticks): clump -> ramen port, in an S
    noodle((748, 598), (700, 498), (628, 442), (596, 478), 8)
    # chopsticks from paw to the lifted clump, dark-outlined
    capsule(620, 526, 772, 602, 10, INK)
    capsule(620, 526, 772, 602, 6, C("#8a5a2b"))
    capsule(650, 574, 786, 626, 10, INK)
    capsule(650, 574, 786, 626, 6, C("#a06a33"))
    # paw gripping them
    circle(636, 554, 36, INK)
    circle(636, 554, 30, C("#e88b3a"))
    for dx, dy in ((-14, -16), (6, -20), (20, -8)):
        circle(636 + dx, 554 + dy, 7.5, C("#f7c08a"))
    circle(636, 566, 11, C("#f7c08a"))
    # lifted clump + strands falling back to the cup
    ellipse(768, 618, 40, 26, C("#d98e26"))
    ellipse(768, 613, 34, 21, C("#ffd66e"))
    noodle((752, 632), (736, 676), (762, 690), (748, 648), 5)
    noodle((786, 630), (800, 672), (776, 692), (790, 650), 5)
    # ...and inside the helmet, port -> mouth
    noodle((596, 478), (540, 502), (492, 492), (452, 514), 8)
    # escaped zero-G bits orbiting the cup
    circle(884, 560, 30, INK)                          # narutomaki slice
    circle(884, 560, 25, WHITE)
    arc(884, 560, 14, 0, 300, 8, C("#ff8fa3"))
    circle(884, 560, 5, C("#ff8fa3"))
    rellipse(596, 806, 44, 34, -20, INK)               # halved egg
    rellipse(596, 806, 38, 28, -20, WHITE)
    circle(596, 806, 16, C("#f5a623"))
    circle(590, 800, 5, C("#ffd66e"))
    for (x, y, r) in ((902, 700, 13), (566, 700, 10), (880, 812, 9),
                      (640, 910, 11), (920, 620, 7)):  # broth droplets
        circle(x, y, r, C("#d98e26"))
        circle(x, y, r - 3, C("#f2a65a"))
        circle(x - r * 0.35, y - r * 0.35, r * 0.28, WHITE, 0.9)
    for (x, y) in ((852, 470), (548, 884), (934, 760)):  # spring onion rings
        ring(x, y, 12, 7, C("#3fae6a"))
    # a stray noodle squiggle drifting top-left
    noodle((62, 252), (122, 206), (96, 306), (158, 282), 6)
    noodle((84, 512), (142, 484), (118, 556), (176, 536), 5)


def foreground_sparkles():
    for (x, y, r) in ((120, 150, 12), (930, 150, 10), (150, 880, 9), (950, 920, 12)):
        poly([(x, y - r), (x + r * 0.28, y - r * 0.28), (x + r, y),
              (x + r * 0.28, y + r * 0.28), (x, y + r), (x - r * 0.28, y + r * 0.28),
              (x - r, y), (x - r * 0.28, y - r * 0.28)], C("#ffe9a8"), 0.9)


def write_png(path):
    raw = bytearray()
    for y in range(H):
        raw.append(0)
        for x in range(W):
            r = g = b = 0
            for dy in range(S):
                i = ((y * S + dy) * CW + x * S) * 3
                for dx in range(S):
                    j = i + dx * 3
                    r += px[j]
                    g += px[j + 1]
                    b += px[j + 2]
            n = S * S
            raw += bytes((r // n, g // n, b // n))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)
    return len(png)


def main():
    background()
    porthole()
    tether_and_pack()
    body()
    head()
    helmet()
    ramen()
    foreground_sparkles()
    out = "/output/entry.png"
    if not os.path.isdir("/output"):
        out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "entry.png")
    size = write_png(out)
    print(f"wrote {out} ({size} bytes, {W}x{H})")


if __name__ == "__main__":
    main()
