"""노치 안의 살아 있는 표시 (빛 구슬). 목소리에 반응하고, 상태마다 색이 바뀜.

세 가지 모양 (설정 > 디자인 > 노치 모양):
- "sphere"  별빛 구   : 점 56개가 이어진 빛의 그물 공. 천천히 돌고, 말소리에 맞춰 점들이 바깥으로 퍼짐.
- "rings"   빛 고리   : 기울어진 고리 세 개가 서로 다른 방향으로 도는 자이로. 가운데 빛 알맹이가 목소리에 맞춰 커짐.
- "strands" 빛 실     : 세 가닥의 빛 실이 꼬이며 흐름. 말소리가 크면 물결이 커짐.

색: 듣기=얼음빛 파랑, 생각=보라, 대답=금빛, 알림=흰빛, 오류=호박색. 깜빡이지 않고 '움직임'으로만 살아 있음을 보여 줌.
가벼움: 점 위치는 미리 계산해 두고 회전만 함. 그림 크기는 노치 안 작은 칸(지름 30px 안팎)뿐이라
한 장 그리는 데 1~3ms. 가만히 있으면 overlay 가 초당 15장으로 낮춤.
"""
from __future__ import annotations

import math
import random
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

LOOKS = [
    ("sphere", "별빛 구 · 이어진 빛의 그물 공 (추천)"),
    ("rings", "빛 고리 · 서로 다르게 도는 고리 세 개"),
    ("strands", "빛 실 · 꼬이며 흐르는 세 가닥"),
    ("simple", "단순하게 · 지난 버전의 작은 점과 막대"),
]

ICE = (124, 196, 255)        # #7CC4FF (아하)
ICE_DEEP = (58, 112, 255)
VIOLET = (169, 154, 245)     # #A99AF5
VIOLET_DEEP = (110, 76, 235)
GOLD = (244, 198, 106)       # #F4C66A
GOLD_DEEP = (255, 136, 44)
WHITE = (236, 238, 245)
AMBER = (255, 170, 66)       # #FFAA42 (오류는 구 대신 고정된 느낌표라 금빛과 헷갈리지 않음)
AMBER_DEEP = (235, 110, 40)
IDLE = (120, 122, 130)

# 상태별 (밝은 색, 깊은 색)
PALETTE = {
    "listening": (ICE, ICE_DEEP),
    "thinking": (VIOLET, VIOLET_DEEP),
    "speaking": (GOLD, GOLD_DEEP),
    "alert": (WHITE, (150, 160, 190)),
    "error": (AMBER, AMBER_DEEP),
    "idle": (IDLE, (70, 72, 80)),
}
# 상태별 도는 빠르기 (라디안/초)
SPIN = {"listening": 0.55, "thinking": 2.2, "speaking": 0.9, "alert": 0.4, "error": 0.25, "idle": 0.15}


def colors(state: str) -> tuple:
    return PALETTE.get(state, PALETTE["idle"])


# ---------------------------------------------------------------- 미리 계산
@lru_cache(maxsize=1)
def _sphere_points(n: int = 56) -> tuple:
    """고르게 퍼진 구 위의 점(피보나치) + 가까운 점끼리 잇는 선 + 점마다 고유한 위상."""
    pts = []
    ga = math.pi * (3 - math.sqrt(5))
    for i in range(n):
        y = 1 - (i + 0.5) * 2 / n
        r = math.sqrt(1 - y * y)
        th = ga * i
        pts.append((math.cos(th) * r, y, math.sin(th) * r))
    rnd = random.Random(7)
    phase = [rnd.random() * math.tau for _ in range(n)]
    edges = set()
    for i, a in enumerate(pts):
        near = sorted(range(n), key=lambda j: sum((a[k] - pts[j][k]) ** 2 for k in range(3)))[1:4]
        for j in near:
            if rnd.random() < 0.7:
                edges.add((min(i, j), max(i, j)))
    # 듬성듬성 가로지르는 긴 실 몇 개 (그물 느낌)
    for _ in range(3):
        i, j = rnd.randrange(n), rnd.randrange(n)
        if i != j:
            edges.add((min(i, j), max(i, j)))
    return tuple(pts), tuple(sorted(edges)), tuple(phase)


def _rot(p, ay: float, ax: float):
    x, y, z = p
    c, s = math.cos(ay), math.sin(ay)
    x, z = x * c + z * s, -x * s + z * c
    c, s = math.cos(ax), math.sin(ax)
    y, z = y * c - z * s, y * s + z * c
    return x, y, z


def _rgba(col, a: float) -> tuple:
    return (int(col[0]), int(col[1]), int(col[2]), max(0, min(255, int(a * 255))))


def _mix(a, b, f: float) -> tuple:
    return tuple(a[k] + (b[k] - a[k]) * f for k in range(3))


@lru_cache(maxsize=64)
def _soft_dot(rgb: tuple, r: int) -> Image.Image:
    """가운데가 밝고 가장자리로 사라지는 빛 (알맹이·후광)."""
    size = r * 2 + 2
    g = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(g)
    steps = max(4, r)
    for k in range(steps, 0, -1):
        f = k / steps
        a = (1 - f) ** 1.8
        rr = r * f
        d.ellipse([r + 1 - rr, r + 1 - rr, r + 1 + rr, r + 1 + rr], fill=rgb + (int(255 * a),))
    return g


def _paste_glow(img: Image.Image, cx: float, cy: float, rgb: tuple, r: float) -> None:
    rgb = tuple(int(c) for c in rgb)
    g = _soft_dot(rgb, max(2, int(r)))
    img.alpha_composite(g, (int(cx - g.width / 2), int(cy - g.height / 2)))


# ---------------------------------------------------------------- 그리기
def draw(look: str, state: str, level: float, t: float, size: float, col=None, born: float = 9.0,
         ss: float = 2.0) -> Image.Image:
    """지름 size(논리 px) 의 빛 표시를 ss 배 크기 RGBA 로 그려 돌려줌.
    col: (밝은 색, 깊은 색) — 상태가 바뀔 때 overlay 가 섞어서 넘겨줌. born: 나타난 지 몇 초 (처음엔 살짝 커졌다 자리 잡음)."""
    hi, deep = col if col else colors(state)
    lvl = max(0.0, min(1.0, level))
    if state == "speaking":
        lvl = 0.25 + 0.75 * lvl
    elif state not in ("listening",):
        lvl = 0.0
    pop = 1.0 + 0.32 * math.exp(-born * 7.0) * math.cos(born * 9.0) if born < 0.9 else 1.0
    W = H = max(4, int(size * ss * 1.5))   # 퍼지는 빛을 위해 여유
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cx, cy = W / 2, H / 2
    R = size * ss * 0.5 * pop
    if state == "error":
        _error_mark(img, cx, cy, R, hi)
    elif look == "rings":
        _rings(img, cx, cy, R, state, lvl, t, hi, deep)
    elif look == "strands":
        _strands(img, cx, cy, R, state, lvl, t, hi, deep)
    else:
        _sphere(img, cx, cy, R, state, lvl, t, hi, deep)
    return img


def _glow_pass(layer: Image.Image, ss: float, strength: float = 1.0) -> Image.Image:
    """선명한 그림 아래에 번진 빛을 깔아 '빛나는' 느낌."""
    blur = layer.filter(ImageFilter.GaussianBlur(max(1.0, 1.6 * ss)))
    if strength != 1.0:
        a = blur.getchannel("A").point(lambda v: int(min(255, v * strength)))
        blur.putalpha(a)
    out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    out.alpha_composite(blur)
    out.alpha_composite(layer)
    return out


def _sphere(img, cx, cy, R, state, lvl, t, hi, deep):
    pts, edges, phase = _sphere_points()
    ay = t * SPIN.get(state, 0.5)
    ax = 0.42 + 0.08 * math.sin(t * 0.3)
    proj = []
    for i, p in enumerate(pts):
        x, y, z = _rot(p, ay, ax)
        # 말소리: 점마다 다른 박자로 바깥으로 퍼짐. 조용할 땐 아주 살짝 숨 쉬듯 (크기 고정에 가깝게)
        wob = math.sin(t * 7.0 + phase[i] * 3) * 0.5 + 0.5
        k = 1.0 + lvl * 0.42 * wob + 0.025 * math.sin(t * 1.3 + phase[i])
        if state == "thinking":
            k *= 1.0 + 0.08 * math.sin(t * 4 + y * 5)
        depth = (z + 1) / 2
        proj.append((cx + x * R * k, cy + y * R * k, depth))
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    lw = max(1, int(R / 26))
    for i, j in edges:
        a, b = proj[i], proj[j]
        dep = (a[2] + b[2]) / 2
        c = _mix(deep, hi, dep)
        d.line([a[0], a[1], b[0], b[1]], fill=_rgba(c, 0.08 + 0.34 * dep * dep), width=lw)
    for x, y, dep in sorted(proj, key=lambda q: q[2]):
        r = R / 22 * (0.6 + 1.0 * dep)
        c = _mix(deep, hi, dep)
        d.ellipse([x - r, y - r, x + r, y + r], fill=_rgba(c, 0.30 + 0.70 * dep))
    out = _glow_pass(layer, R / 15, 1.4)
    # 가운데 알맹이: 말소리에 따라 커짐 (조용하면 작고 일정)
    core = R * (0.22 + 0.30 * lvl)
    _paste_glow(out, cx, cy, _mix(hi, (255, 255, 255), 0.35), core * 1.8)
    img.alpha_composite(out)


def _ellipse_pts(cx, cy, R, ay, ax, n=56):
    res = []
    for k in range(n + 1):
        a = k / n * math.tau
        p = (math.cos(a), 0.0, math.sin(a))
        x, y, z = _rot(p, ay, ax)
        res.append((cx + x * R, cy + y * R, (z + 1) / 2, k))
    return res


def _rings(img, cx, cy, R, state, lvl, t, hi, deep):
    sp = SPIN.get(state, 0.5)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    lw = max(1, int(R / 14))
    specs = [(t * sp * 1.0, 1.15, 1.0), (-t * sp * 1.4 + 1.0, 0.35, 0.86), (t * sp * 0.8 + 2.2, -0.75, 0.72)]
    for n, (ay, ax, scl) in enumerate(specs):
        r = R * scl * (1 + 0.16 * lvl * (0.6 + 0.4 * math.sin(t * 6 + n)))
        pts = _ellipse_pts(cx, cy, r, ay, ax + 0.25 * math.sin(t * 0.4 + n))
        for (x0, y0, d0, k), (x1, y1, d1, _k) in zip(pts, pts[1:]):
            if (k + n * 3) % 9 in (4,):        # 틈: 이어진 고리가 아니라 빛줄기처럼
                continue
            dep = (d0 + d1) / 2
            c = _mix(deep, hi, dep)
            d.line([x0, y0, x1, y1], fill=_rgba(c, 0.18 + 0.75 * dep * dep), width=lw)
        # 고리를 따라 도는 불꽃 하나
        a = (t * (1.2 + n * 0.5) * (1 + sp)) % math.tau
        x, y, z = _rot((math.cos(a), 0.0, math.sin(a)), ay, ax + 0.25 * math.sin(t * 0.4 + n))
        _paste_glow(layer, cx + x * r, cy + y * r, _mix(hi, (255, 255, 255), 0.5), R / 7 * (0.6 + (z + 1) / 2))
    out = _glow_pass(layer, R / 15, 1.2)
    core = R * (0.20 + 0.32 * lvl)
    _paste_glow(out, cx, cy, _mix(hi, (255, 255, 255), 0.45), core * 1.7)
    img.alpha_composite(out)


def _strands(img, cx, cy, R, state, lvl, t, hi, deep):
    """가로로 긴 세 가닥 (지름 대신 폭 2.6R 를 씀)."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    span = min(img.width * 0.48, R * 1.45)
    amp = R * (0.16 + 0.62 * lvl)   # 조용히 들을 때도 살짝 물결 (Gemini: 멈춘 것처럼 안 보이게)
    speed = 2.4 + SPIN.get(state, 0.5) * 2
    lw = max(1, int(R / 13))
    n = 42
    for s_i in range(3):
        ph = s_i * math.tau / 3
        prev = None
        for k in range(n + 1):
            u = k / n * 2 - 1                     # -1..1
            env = (1 - u * u) ** 1.4              # 양 끝은 가늘게 모임
            wave = math.sin(u * 4.2 + t * speed + ph) * (0.75 + 0.25 * math.sin(t * 1.7 + s_i))
            x = cx + u * span
            y = cy + wave * amp * env
            depth = (math.cos(u * 4.2 + t * speed + ph) + 1) / 2   # 꼬일 때 앞에 오는 가닥이 밝게
            if prev:
                c = _mix(deep, hi, depth)
                d.line([prev[0], prev[1], x, y], fill=_rgba(c, 0.25 + 0.7 * depth * env), width=lw)
            prev = (x, y)
    out = _glow_pass(layer, R / 13, 1.5)
    img.alpha_composite(out)


def _error_mark(img, cx, cy, R, col):
    """오류: 움직이지 않는 호박색 원 + 검은 느낌표 (색 없이 모양만 봐도 구분)."""
    _paste_glow(img, cx, cy, col, R * 1.15)
    d = ImageDraw.Draw(img)
    r = R * 0.62
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=tuple(int(c) for c in col) + (255,))
    w = r * 0.18
    d.rounded_rectangle([cx - w, cy - r * 0.58, cx + w, cy + r * 0.14], radius=w, fill=(0, 0, 0, 255))
    d.ellipse([cx - w, cy + r * 0.32, cx + w, cy + r * 0.32 + 2 * w], fill=(0, 0, 0, 255))
