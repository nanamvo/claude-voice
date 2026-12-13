"""노치 안의 살아 있는 표시 (빛 구슬). 목소리에 반응하고, 상태마다 색이 바뀜.

세 가지 모양 (설정 > 디자인 > 노치 모양):
- "sphere"  별빛 구   : 점 56개가 이어진 빛의 그물 공. 천천히 돌고, 말소리에 맞춰 점들이 바깥으로 퍼짐.
- "rings"   빛 고리   : 기울어진 고리 세 개가 서로 다른 방향으로 도는 자이로. 가운데 빛 알맹이가 목소리에 맞춰 커짐.
- "strands" 빛 실     : 세 가닥의 빛 실이 꼬이며 흐름. 말소리가 크면 물결이 커짐.
선 물결 (점 없이 선만, 노치 오른쪽에 가로로 길게):
- "ripple"  겹물결   : 가는 선 다섯 줄이 서로 다른 박자로 겹쳐 일렁임. 양 끝은 잔잔하고 가운데가 출렁임.
- "ribbon"  빛 리본  : 한 장의 리본이 비틀리며 흐름. 앞면은 밝고, 뒤집히는 곳은 가는 선만 남음.
- "aurora"  오로라   : 머리카락처럼 가는 선 아홉 줄이 다발로 흘러 비단처럼 퍼졌다 모임.

원형 파형 (노치 왼쪽 동그란 자리, 둘레를 따라 네온 그라데이션):
- "burst"   빛살 고리 : 원 둘레에서 뻗는 가는 선 48개, 소리만큼 길어짐.
- "loops"   일렁 고리 : 물결 수가 다른 원 선 네 겹이 겹쳤다 갈라짐.
- "silk"    실타래    : 가는 원 선 일곱 줄이 고리 모양 리본으로 비틀리며 돎.

색: 듣기=얼음빛 파랑, 생각=초록, 대답=금빛, 알림=흰빛, 오류=호박색. 깜빡이지 않고 '움직임'으로만 살아 있음을 보여 줌.
가벼움: 점 위치는 미리 계산해 두고 회전만 함. 그림 크기는 노치 안 작은 칸(지름 30px 안팎)뿐이라
한 장 그리는 데 1~3ms. 가만히 있으면 overlay 가 초당 15장으로 낮춤.
"""
from __future__ import annotations

import math
import random
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

LOOKS = [
    ("sphere", "별빛 구 · 이어진 빛의 그물 공"),
    ("rings", "빛 고리 · 서로 다르게 도는 고리 세 개"),
    ("strands", "빛 실 · 꼬이며 흐르는 세 가닥 (추천)"),
    ("ripple", "겹물결 · 가는 선 다섯 줄이 겹쳐 일렁임"),
    ("ribbon", "빛 리본 · 비틀리며 흐르는 한 장의 리본"),
    ("aurora", "오로라 · 비단처럼 퍼졌다 모이는 선 다발"),
    ("burst", "빛살 고리 · 소리만큼 뻗는 방사형 선"),
    ("loops", "일렁 고리 · 겹친 원 선이 출렁임"),
    ("silk", "실타래 · 가는 선 다발이 비틀리며 도는 고리"),
    ("simple", "단순하게 · 지난 버전의 작은 점과 막대"),
]

# 상태 색: '색약 친화 색' 기준 (듣는 중과 생각 중이 잘 구별되게).
# 생각 중은 초록. 노란 초록은 금빛(말하기)과 헷갈리기 쉬워서
# 파랑 쪽으로 살짝 기운 민트빛 초록을 씀 (파랑·금빛 둘 다와 밝기·색상으로 갈림).
# 상태마다 움직임도 다름 (_strands, _state_motion 참고).
ICE = (82, 172, 255)         # 듣기: 맑은 파랑 (중간 밝기, 채도 높음)
ICE_DEEP = (36, 102, 232)
GREEN = (100, 232, 150)      # 생각: 초록 (파랑 쪽으로 살짝)
GREEN_DEEP = (28, 176, 92)
SILVER = (234, 236, 250)     # 예전 생각 색 (은빛)
SILVER_DEEP = (150, 156, 196)
GOLD = (255, 196, 84)        # 말하기: 금빛
GOLD_DEEP = (238, 128, 18)
WHITE = (236, 238, 245)
AMBER = (235, 100, 40)       # 오류: 다홍빛 주황 (금빛보다 어둡게) + 느낌표·멈춘 선 (모양으로도 구분)
AMBER_DEEP = (190, 70, 30)
IDLE = (120, 122, 130)
VIOLET, VIOLET_DEEP = GREEN, GREEN_DEEP   # 예전 이름을 쓰는 곳을 위해 남김

# 상태별 (밝은 색, 깊은 색)
PALETTE = {
    "listening": (ICE, ICE_DEEP),
    "thinking": (GREEN, GREEN_DEEP),
    "speaking": (GOLD, GOLD_DEEP),
    "alert": (WHITE, (150, 160, 190)),
    "error": (AMBER, AMBER_DEEP),
    "idle": (IDLE, (70, 72, 80)),
}
# 상태별 도는 빠르기 (라디안/초)
SPIN = {"listening": 0.55, "thinking": 2.2, "speaking": 0.9, "alert": 0.4, "error": 0.25, "idle": 0.15}


# 노치 오른쪽에 가로로 길게 그리는 선 모양 (왼쪽엔 작은 상태 빛)
WAVES = ("strands", "ripple", "ribbon", "aurora")
# 원형 파형 (노치 왼쪽 동그란 자리, 색은 둘레를 따라 네온 그라데이션)
CIRCLES = ("burst", "loops", "silk")
FX_LOOKS = ("sphere", "rings") + CIRCLES + WAVES


def is_wave(look: str) -> bool:
    return look in WAVES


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
         ss: float = 2.0, spread: float = 0.0, thick: float = 1.0) -> Image.Image:
    """지름 size(논리 px) 의 빛 표시를 ss 배 크기 RGBA 로 그려 돌려줌.
    col: (밝은 색, 깊은 색) — 상태가 바뀔 때 overlay 가 섞어서 넘겨줌. born: 나타난 지 몇 초 (처음엔 살짝 커졌다 자리 잡음)."""
    hi, deep = col if col else colors(state)
    lvl = max(0.0, min(1.0, level))
    if state == "speaking":
        lvl = 0.25 + 0.75 * lvl
    elif state == "listening":
        lvl = min(1.0, (lvl ** 0.6) * 1.2)   # 작은 말소리도 눈에 띄게 (지훈 2026-12-14 '이퀄라이저처럼 번쩍번쩍')
    else:
        lvl = 0.0
    pop = 1.0 + 0.32 * math.exp(-born * 7.0) * math.cos(born * 9.0) if born < 0.9 else 1.0
    W = H = max(4, int(size * ss * 1.5))   # 퍼지는 빛을 위해 여유
    if look in ("ripple", "ribbon", "aurora") and state == "thinking":
        lvl = 0.22 + 0.12 * math.sin(t * 3.0)     # 생각 중에도 선이 살아 흐르게 (납작한 줄 방지)
    if look in ("ripple", "ribbon", "aurora") and state != "error":   # 빛 실은 지난 시안대로 작은 캔버스
        W, H = max(4, int(size * ss * 2.3)), max(4, int(size * ss * 1.3))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cx, cy = W / 2, H / 2
    R = size * ss * 0.5 * pop
    if state == "error":
        _error_mark(img, cx, cy, R, hi)
    elif look == "rings":
        _rings(img, cx, cy, R, state, lvl, t, hi, deep)
    elif look == "strands":
        _strands(img, cx, cy, R, state, lvl, t, hi, deep, spread, thick)
    elif look == "ripple":
        _ripple(img, cx, cy, R, state, lvl, t, hi, deep)
    elif look == "ribbon":
        _ribbon(img, cx, cy, R, state, lvl, t, hi, deep)
    elif look == "aurora":
        _aurora(img, cx, cy, R, state, lvl, t, hi, deep)
    elif look == "burst":
        _burst(img, cx, cy, R, state, lvl, t, hi, deep)
    elif look == "loops":
        _loops(img, cx, cy, R, state, lvl, t, hi, deep)
    elif look == "silk":
        _silk(img, cx, cy, R, state, lvl, t, hi, deep)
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


def _strands(img, cx, cy, R, state, lvl, t, hi, deep, spread=0.0, thick=1.0):
    """빛 실 (지난 시안 그대로): 가로로 긴 세 가닥이 고리처럼 꼬이며 흐름 (지름 대신 폭 2.6R 를 씀).
    spread: 조용할 때(생각 중·말 없을 때)도 가닥 사이를 이만큼 벌려 한 줄로 뭉쳐 보이지 않게 함 (0 = 예전 그대로).
    선은 AA 배 크게, 촘촘한 점으로 그린 뒤 부드럽게 줄임 → 계단·도트가 보이지 않음."""
    AA = 4
    W, H = img.size
    big = Image.new("RGBA", (W * AA, H * AA), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    span = min(W * 0.48, R * 1.45)
    sp = spread * (1 - lvl) ** 2      # 조용할수록 벌리고, 말소리가 크면 예전과 거의 같게
    amp = R * (0.16 + sp + 0.62 * lvl)   # 조용히 들을 때도 살짝 물결
    speed = 2.4 + SPIN.get(state, 0.5) * 2
    eq = state == "listening"
    if eq:
        # 듣는 중: 말소리 크기만큼 크게 출렁이고, 가닥마다 박자가 달라 이퀄라이저처럼 번쩍임
        amp = R * (0.14 + 0.5 * lvl)
        speed += 3.0 * lvl
    lw = max(AA, int(round(R / 13 * AA * thick)))   # thick: 아주 작은 아이콘에서만 선을 굵게
    n = 160
    for s_i in range(3):
        ph = s_i * math.tau / 3
        prev = None
        for k in range(n + 1):
            u = k / n * 2 - 1                     # -1..1
            env = (1 - u * u) ** 1.4              # 양 끝은 가늘게 모임
            wave = math.sin(u * 4.2 + t * speed + ph) * (0.75 + 0.25 * math.sin(t * 1.7 + s_i))
            if eq and lvl > 0.05:
                # 짧은 마디마다 높이가 따로 튀는 막대 느낌 (말소리가 클수록 세게)
                bar = 0.5 + 0.5 * math.sin(t * (13 + 3 * s_i) + u * 9.0 + ph * 2)
                wave *= 1.0 + 0.75 * lvl * bar
            x = (cx + u * span) * AA
            y = (cy + wave * amp * env) * AA
            depth = (math.cos(u * 4.2 + t * speed + ph) + 1) / 2   # 꼬일 때 앞에 오는 가닥이 밝게
            if prev:
                c = _mix(deep, hi, depth)
                if eq:
                    c = _mix(c, (255, 255, 255), 0.35 * lvl * depth)   # 큰 소리엔 하얗게 번쩍
                d.line([prev[0], prev[1], x, y], fill=_rgba(c, 0.25 + 0.7 * depth * env + (0.2 * lvl if eq else 0)),
                       width=lw + (int(AA * 0.6 * lvl) if eq else 0), joint="curve")
            prev = (x, y)
    layer = _shrink(big, (W, H))
    glow = 1.5 - 0.5 * min(1.0, sp * 4)
    if eq:
        glow += 1.2 * lvl          # 말할 때 빛이 크게 번짐
    out = _glow_pass(layer, R / 13 * (1 - 0.35 * min(1.0, sp * 4)) * (1 + 0.6 * lvl if eq else 1), glow)   # 벌릴 땐 번짐을 줄여 선이 또렷하게
    img.alpha_composite(out)


def _shrink(big: Image.Image, size) -> Image.Image:
    """투명한 가장자리가 어둡게 번지지 않도록 알파를 곱한 채로 줄임."""
    return big.convert("RGBa").resize(size, Image.LANCZOS).convert("RGBA")


def still_line(size: float, col, ss: float = 2.0) -> Image.Image:
    """오류일 때 선 물결 자리에 그리는 멈춘 가는 선 (움직임이 멈춘 것으로도 오류를 알 수 있게)."""
    hi, deep = col if col else colors("error")
    W, H = max(4, int(size * ss * 2.3)), max(4, int(size * ss * 1.3))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    span, cy, cx = W * 0.42, H / 2, W / 2
    pts = [(cx + (j / 30 * 2 - 1) * span, cy) for j in range(31)]
    for j, (p0, p1) in enumerate(zip(pts, pts[1:])):
        u = (j + 0.5) / 30 * 2 - 1
        d.line([p0, p1], fill=_rgba(_mix(deep, hi, 0.6), 0.25 + 0.45 * (1 - u * u)), width=max(1, round(size * ss / 28)))
    return img


def _wave_speed(state: str) -> float:
    return 1.6 + SPIN.get(state, 0.5) * 1.6


def _poly(d, pts, col, a, lw):
    if len(pts) > 1:
        d.line(pts, fill=_rgba(col, a), width=lw, joint="curve")


def _ripple(img, cx, cy, R, state, lvl, t, hi, deep):
    """겹물결: 굵은 주선 한 줄(약 1.5px, 밝게) + 가는 보조선 세 줄(1px, 흐리게).
    저마다 파장·속도·방향이 달라 겹쳤다 갈라짐. 양 끝은 (1-u²)² 로 한 점에 모이고,
    가운데가 말소리만큼 출렁임. 빛 번짐은 주선에만 (보조선까지 번지면 뿌옇게 보임)."""
    main = Image.new("RGBA", img.size, (0, 0, 0, 0))
    thin = Image.new("RGBA", img.size, (0, 0, 0, 0))
    dm, dt = ImageDraw.Draw(main), ImageDraw.Draw(thin)
    span = img.width * 0.46
    amp = R * (0.10 + 0.78 * lvl)
    sp = _wave_speed(state)
    n = 48
    lw_main, lw_thin = max(2, round(R / 9.3)), max(1, round(R / 14))
    specs = [  # (파장, 속도 배율, 위상, 밝기) 첫 줄이 주선
        (3.1, 1.00, 0.0, 0.92),
        (4.3, -0.80, 1.7, 0.58),
        (2.4, 0.65, 3.1, 0.50),
        (5.6, 1.35, 4.4, 0.42),
    ]
    for i, (k, v, ph, br) in enumerate(specs):
        breathe = 0.65 + 0.35 * math.sin(t * (0.9 + 0.3 * i) + ph)
        pts = []
        for j in range(n + 1):
            u = j / n * 2 - 1
            env = (1 - u * u) ** 2
            y = math.sin(u * k + t * sp * v + ph) * amp * env * breathe
            if state == "thinking":   # 생각 중: 물결이 한쪽으로 흘러감
                y += math.sin(u * 7 - t * 6 + i) * R * 0.06 * env
            pts.append((cx + u * span, cy + y))
        if i == 0:
            _poly(dm, pts, _mix(deep, hi, 0.92), br, lw_main)
        else:
            _poly(dt, pts, _mix(deep, hi, 0.30 + 0.5 * br), br, lw_thin)
    img.alpha_composite(thin)
    img.alpha_composite(_glow_pass(main, R / 14, 0.9))


def _state_motion(state: str, lvl: float, R: float, quiet: float, loud: float) -> tuple:
    """선 물결들이 같이 쓰는 상태별 움직임: (진폭, 속도 배수, 끝 모양 지수).
    듣기 = 목소리만큼 일렁임, 생각 = 작고 느린 흐름, 말하기 = 양 끝까지 크게 퍼짐."""
    if state == "thinking":
        return R * quiet * 1.2, 0.55, 1.6
    if state == "speaking":
        return R * (quiet * 1.4 + loud * 1.5 * lvl), 1.6, 0.9
    return R * (quiet + loud * 1.3 * lvl), 1.0, 1.6


def _think_pulse(layer: Image.Image, cx: float, cy_at, span: float, t: float, R: float, col) -> None:
    """생각 중: 흰 빛 한 점이 선을 따라 왼쪽에서 오른쪽으로 천천히 지나감."""
    u = ((t * 0.55) % 1.4) * 2 - 1.2
    if -1 < u < 1:
        _paste_glow(layer, cx + u * span, cy_at(u), _mix(col, (255, 255, 255), 0.6), R * 0.32)


def _ribbon(img, cx, cy, R, state, lvl, t, hi, deep):
    """빛 리본: 가운데 줄을 따라 폭이 cos 로 바뀌어 비틀리는 것처럼 보임.
    앞면(폭이 넓은 곳)은 반투명하게 채우고, 두 가장자리는 밝은 선."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    span = img.width * 0.45
    amp, msp, epow = _state_motion(state, lvl, R, 0.10, 0.45)
    sp = _wave_speed(state) * msp
    width = R * ((0.20 if state == "thinking" else 0.30) + 0.25 * lvl)
    n = 40
    top, bot = [], []
    for j in range(n + 1):
        u = j / n * 2 - 1
        env = (1 - u * u) ** epow
        mid = math.sin(u * 2.6 + t * sp * 0.8) * amp * env
        tw = math.cos(u * 4.4 - t * sp * 0.9)          # 비틀림: +1 앞면, 0 옆면, -1 뒷면
        w = width * tw * env
        x = cx + u * span
        top.append((x, cy + mid - w, tw))
        bot.append((x, cy + mid + w, tw))
    # 면: 칸마다 사다리꼴로 채움, 앞면일수록 진하게
    for j in range(n):
        a0, a1, b0, b1 = top[j], top[j + 1], bot[j], bot[j + 1]
        f = (a0[2] + a1[2]) / 2
        face = abs(f)
        col = _mix(deep, hi, 0.5 + 0.5 * f)
        d.polygon([a0[:2], a1[:2], b1[:2], b0[:2]], fill=_rgba(col, 0.05 + 0.20 * face * face))
    lw = max(1, int(R / 14))
    _poly(d, [p[:2] for p in top], _mix(deep, hi, 0.9), 0.95, lw)
    _poly(d, [p[:2] for p in bot], _mix(deep, hi, 0.55), 0.75, lw)
    if state == "thinking":
        _think_pulse(layer, cx, lambda u: cy + math.sin(u * 2.6 + t * sp * 0.8) * amp * (1 - u * u) ** epow,
                     span, t, R, hi)
    out = _glow_pass(layer, R / 13, 1.4)
    img.alpha_composite(out)


def _aurora(img, cx, cy, R, state, lvl, t, hi, deep):
    """오로라: 다섯 줄이 같은 물결을 조금씩 어긋나게 타서 다발처럼 흐름.
    왼쪽 1/3 에서는 한 줄로 모였다가 오른쪽으로 갈수록 부채처럼 퍼짐 (좌우가 달라 흔한 파형과 구분).
    가운데 주선만 굵고 밝게(약 1.5px), 빛 번짐도 주선에만."""
    main = Image.new("RGBA", img.size, (0, 0, 0, 0))
    thin = Image.new("RGBA", img.size, (0, 0, 0, 0))
    dm, dt = ImageDraw.Draw(main), ImageDraw.Draw(thin)
    span = img.width * 0.46
    amp, msp, epow = _state_motion(state, lvl, R, 0.14, 0.62)
    spread = R * ((0.12 if state == "thinking" else 0.30) + 0.40 * lvl + 0.06 * math.sin(t * 0.8))
    sp = _wave_speed(state) * msp
    lw_main, lw_thin = max(2, round(R / 9.3)), max(1, round(R / 14))
    lines = 5
    n = 44
    for i in range(lines):
        f = i / (lines - 1) * 2 - 1                    # -1..1 다발 안 위치 (0 이 주선)
        lag = f * 0.55
        pts = []
        for j in range(n + 1):
            u = j / n * 2 - 1
            env = (1 - u * u) ** epow
            x = (u + 1 / 3) / (4 / 3)                  # 왼쪽 1/3 까지 0, 오른쪽 끝 1
            fanw = 0.0 if x <= 0 else x * x * (3 - 2 * x)
            base = math.sin(u * 3.0 + t * sp * 0.9 + lag * fanw) * 0.7 \
                + math.sin(u * 5.3 - t * sp * 0.5 + lag * 1.7 * fanw) * 0.3
            fan = (0.75 + 0.25 * math.sin(u * 2.2 + t * 1.1)) * spread * f * fanw
            pts.append((cx + u * span, cy + base * amp * env + fan * (0.7 + 0.3 * env)))
        if f == 0:
            _poly(dm, pts, _mix(deep, hi, 0.92), 0.92, lw_main)
            if state == "thinking":
                ys = {round((p[0] - cx) / span, 3): p[1] for p in pts}
                _think_pulse(main, cx, lambda u: min(ys.items(), key=lambda kv: abs(kv[0] - u))[1],
                             span, t, R, hi)
        else:
            c = 1 - abs(f)
            _poly(dt, pts, _mix(deep, hi, 0.35 + 0.5 * c), 0.45 + 0.20 * c, lw_thin)
    img.alpha_composite(thin)
    img.alpha_composite(_glow_pass(main, R / 14, 0.9))


@lru_cache(maxsize=256)
def _side_hue(hi: tuple) -> tuple:
    import colorsys
    h, l, sat = colorsys.rgb_to_hls(*(c / 255 for c in hi))
    shift = 0.15 if h > 0.4 else -0.10      # 파랑·보라는 분홍 쪽, 금빛은 주황·다홍 쪽 (초록으로 안 가게)
    return tuple(c * 255 for c in colorsys.hls_to_rgb((h + shift) % 1, min(0.72, l), min(1.0, sat * 1.25)))


def _neon(hi, deep, a: float, t: float) -> tuple:
    """둘레 각도 a 에 따른 네온 그라데이션: 밝은 색 → 깊은 색 → 색상을 옆으로 돌린 색 → 다시 밝은 색.
    상태 색(파랑·보라·금빛)은 그대로 알아볼 수 있게 옆 색은 36~54° 만 돌림. 천천히 둘레를 따라 흐름."""
    side = _side_hue(tuple(int(c) for c in hi))
    f = (math.sin(a + t * 0.7) + 1) / 2
    g = (math.sin(a * 2 - t * 0.5) + 1) / 2
    return _mix(_mix(hi, deep, f * 0.6), side, g * 0.7)


def _noise(a: float, t: float, seed: int = 0) -> float:
    """둘레를 따라 부드럽게 오르내리는 값 0..1 (막대 길이가 소리처럼 들쭉날쭉하지만 튀지 않게)."""
    return (math.sin(a * 3 + t * 2.3 + seed) * 0.45 + math.sin(a * 7 - t * 3.1 + seed * 2) * 0.35
            + math.sin(a * 13 + t * 4.7 + seed * 3) * 0.20 + 1) / 2


def _burst(img, cx, cy, R, state, lvl, t, hi, deep):
    """빛살 고리: 원 둘레에서 바깥으로 뻗는 가는 선 36개 (GPT·제미나이 검토로 48→36, 작은 노치에서 뭉개지지 않게). 소리가 크면 길게, 조용하면 짧은 눈금처럼.
    길이는 둘레를 따라 부드럽게 출렁여서 소리 파형처럼 보임. 천천히 돎."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    n = 36
    r0 = R * 0.50
    rot = t * SPIN.get(state, 0.5) * 0.35
    lw = max(1, round(R / 14))
    think = state == "thinking"
    for i in range(n):
        a = i / n * math.tau + rot
        if think:     # 생각 중: 길어진 부분이 둘레를 따라 돎
            k = (math.cos(a - t * 3.2) + 1) / 2
            ln = R * (0.10 + 0.30 * k ** 3)
        else:
            ln = R * (0.08 + 0.05 * _noise(a, t * 0.4) + lvl * 0.42 * _noise(a, t, 1))
        ca, sa = math.cos(a), math.sin(a)
        c = _neon(hi, deep, a, t)
        d.line([cx + ca * r0, cy + sa * r0, cx + ca * (r0 + ln), cy + sa * (r0 + ln)],
               fill=_rgba(c, 0.55 + 0.4 * min(1.0, ln / (R * 0.45))), width=lw)
    # 안쪽 가는 원 (선들이 떠 있지 않게)
    rr = r0 * 0.86
    d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=_rgba(_mix(deep, hi, 0.6), 0.35), width=1)
    img.alpha_composite(_glow_pass(layer, R / 16, 0.9))


def _loop_pts(cx, cy, r, amp, k, ph, n=60, wob=None):
    pts = []
    for j in range(n + 1):
        a = j / n * math.tau
        rr = r + amp * math.sin(k * a + ph) + (wob(a) if wob else 0)
        pts.append((cx + math.cos(a) * rr, cy + math.sin(a) * rr, a))
    return pts


def _grad_line(d, pts, hi, deep, t, alpha, lw):
    for (x0, y0, a0), (x1, y1, _a1) in zip(pts, pts[1:]):
        d.line([x0, y0, x1, y1], fill=_rgba(_neon(hi, deep, a0, t), alpha), width=lw)


def _loops(img, cx, cy, R, state, lvl, t, hi, deep):
    """일렁 고리: 원 선 세 겹 (검토 의견대로 4→3, 덜 엉키게). 저마다 물결 수(3·4·5)와 도는 방향이 달라 겹쳤다 갈라짐.
    주선 한 줄만 굵고 빛나고, 나머지는 가늘고 흐리게 (선 물결과 같은 규칙)."""
    main = Image.new("RGBA", img.size, (0, 0, 0, 0))
    thin = Image.new("RGBA", img.size, (0, 0, 0, 0))
    dm, dt = ImageDraw.Draw(main), ImageDraw.Draw(thin)
    sp = SPIN.get(state, 0.5)
    base = R * 0.62
    amp0 = R * (0.04 + 0.17 * lvl)
    if state == "thinking":
        amp0 = R * (0.10 + 0.04 * math.sin(t * 3))
    specs = [(4, 1.0, 0.0, 0.92), (3, -0.7, 1.3, 0.45), (5, 0.55, 2.6, 0.38)]
    lw_main, lw_thin = max(2, round(R / 9.3)), max(1, round(R / 14))
    for i, (k, v, ph, br) in enumerate(specs):
        amp = amp0 * (0.75 + 0.25 * math.sin(t * (1.1 + 0.3 * i) + ph))
        pts = _loop_pts(cx, cy, base * (1 - 0.05 * i), amp, k, t * sp * 2.0 * v + ph)
        if i == 0:
            _grad_line(dm, pts, hi, deep, t, br, lw_main)
        else:
            _grad_line(dt, pts, hi, deep, t + i, br, lw_thin)
    img.alpha_composite(thin)
    img.alpha_composite(_glow_pass(main, R / 14, 0.9))


def _silk(img, cx, cy, R, state, lvl, t, hi, deep):
    """실타래: 가는 원 선 다섯 줄이 (검토 의견대로 7→5, 주선만 밝고 나머지는 흐리게) 같은 물결을 조금씩 어긋나게 타서 고리 모양의 리본이 됨.
    리본 폭이 둘레를 따라 넓어졌다 좁아져서 비틀리며 도는 것처럼 보임."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    sp = SPIN.get(state, 0.5)
    base = R * 0.60
    amp = R * (0.03 + 0.09 * lvl)
    width = R * (0.07 + 0.15 * lvl)
    if state == "thinking":
        amp, width = R * 0.06, R * 0.14
    lines = 5
    rot = t * sp * 0.8
    for i in range(lines):
        f = i / (lines - 1) * 2 - 1
        wob = (lambda a, f=f: width * f * math.cos(2 * a - rot * 1.5)
               + amp * 0.4 * math.sin(5 * a + t * 2.1 + f * 0.8))
        pts = _loop_pts(cx, cy, base, amp, 3, rot + f * 0.35, n=64, wob=wob)
        c = 1 - abs(f)
        _grad_line(d, pts, hi, deep, t, 0.30 + 0.65 * c ** 2, 1 if i != lines // 2 else max(1, round(R / 11)))
    img.alpha_composite(_glow_pass(layer, R / 15, 1.0))


def _error_mark(img, cx, cy, R, col):
    """오류: 움직이지 않는 호박색 원 + 검은 느낌표 (색 없이 모양만 봐도 구분)."""
    _paste_glow(img, cx, cy, col, R * 1.15)
    d = ImageDraw.Draw(img)
    r = R * 0.62
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=tuple(int(c) for c in col) + (255,))
    w = r * 0.18
    d.rounded_rectangle([cx - w, cy - r * 0.58, cx + w, cy + r * 0.14], radius=w, fill=(0, 0, 0, 255))
    d.ellipse([cx - w, cy + r * 0.32, cx + w, cy + r * 0.32 + 2 * w], fill=(0, 0, 0, 255))
