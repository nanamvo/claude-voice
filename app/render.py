"""노치·팝업 그림 그리기 (Pillow).

Tk 기본 도형은 윈도우에서 가장자리가 계단처럼 보여서, 한 장의 투명 그림을 2배 크기로
그린 뒤 줄여서(부드러운 가장자리) 화면에 올립니다. 미리보기 그림도 같은 코드로 만듭니다.
"""
from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# ---------------------------------------------------------------- 색 (검정 바탕 + Claude 코랄 한 가지)
BLACK = (0, 0, 0, 255)
CARD = (17, 17, 19, 255)  # 아하: #111113
CARD_LINE = (42, 42, 46, 255)  # 아하: #2A2A2E
FG = (244, 244, 245, 255)  # 아하: #F4F4F5
SUB = (161, 161, 170, 255)  # 아하: #A1A1AA (상태 글자 조금 더 밝게)
DIM = (99, 99, 102, 255)
LABEL = (212, 212, 220, 255)  # 아하: 빛 구슬 옆 상태 글자 #D4D4DC
CORAL = (217, 119, 87, 255)
CORAL_HI = (250, 176, 145, 255)  # GPT 목업: 하이라이트 +12%
AMBER = (242, 184, 75, 255)  # 아하: 알림 #F2B84B
BUBBLE = (44, 44, 48, 255)

SS = 2  # 도형 2배로 그려서 줄임

STATE_LABEL = {"listening": "듣고 있어요", "thinking": "생각 중", "speaking": "말하는 중", "alert": "알림", "error": "오류",
               "idle": "\"클로드\"라고 불러 주세요"}


# ---------------------------------------------------------------- 글꼴
def _font_files() -> list[tuple[str, str]]:
    """(보통, 굵게) 후보. Pretendard 가 깔려 있으면 우선."""
    win = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"
    here = Path(__file__).resolve().parent.parent / "assets" / "fonts"
    cands = []
    for base in (here, local, win):
        cands.append((base / "Pretendard-Regular.otf", base / "Pretendard-SemiBold.otf"))
    cands += [
        (win / "malgun.ttf", win / "malgunbd.ttf"),
        (Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
         Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc")),
        (Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"), Path("/System/Library/Fonts/AppleSDGothicNeo.ttc")),
    ]
    return [(str(a), str(b)) for a, b in cands if a.exists()]


@lru_cache(maxsize=64)
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    files = _font_files()
    if files:
        reg, bd = files[0]
        path = bd if bold and Path(bd).exists() else reg
        try:
            idx = 1 if path.endswith(".ttc") and "CJK" in path else 0  # Noto CJK: 1번이 한국어
            return ImageFont.truetype(path, size, index=idx)
        except OSError:
            pass
    return ImageFont.load_default()


def text_w(text: str, f: ImageFont.FreeTypeFont) -> float:
    return f.getlength(text)


def wrap(text: str, f, width: float, max_lines: int) -> list[str]:
    return list(_wrap(text, f, round(width), max_lines))


@lru_cache(maxsize=256)
def _wrap(text: str, f, width: float, max_lines: int) -> tuple:
    """글자 단위 줄바꿈 (한국어는 띄어쓰기가 적어서), 넘치면 … 처리."""
    words = text.replace("\n", " ").split(" ")
    lines, cur = [], ""
    for wd in words:
        cand = (cur + " " + wd).strip()
        if text_w(cand, f) <= width:
            cur = cand
            continue
        if cur:
            lines.append(cur)
            cur = ""
        # 단어 자체가 길면 글자 단위로
        for ch in wd:
            if text_w(cur + ch, f) > width:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and text_w(last + "…", f) > width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return tuple(lines)


# ---------------------------------------------------------------- 상태
@dataclass
class View:
    mode: str = "notch"          # notch | popup
    state: str = "listening"     # listening | thinking | speaking | alert | idle
    w: float = 200               # 지금(움직이는 중) 크기, 논리 픽셀
    h: float = 36
    user_text: str = ""
    reply: str = ""
    level: float = 0.0           # 마이크/말소리 크기 0~1
    t: float = 0.0               # 애니메이션 시간(초)
    text_alpha: float = 1.0      # 글자 나타나기
    history: list = field(default_factory=list)  # [(사용자, 대답)]
    scale: float = 1.0           # 화면 배율 (125% = 1.25)
    style: str = "calm"          # 노치 색: calm | coral | color
    orb: tuple | None = None     # 지금 구슬 색 (상태가 바뀔 때 부드럽게 넘어가도록 overlay 가 섞어서 줌)
    look: str = "strands"        # 노치 모양: notch_fx.LOOKS 의 키 (sphere | rings | strands | ripple | ribbon | aurora | simple)
    born: float = 9.0            # 노치가 나타난 지 몇 초 (처음에 빛 구슬이 살짝 커졌다 자리 잡음)
    size: float = 1.0            # 작은 노치(듣기·생각 중) 크기 배율. 말이 펼쳐진 노치는 그대로
    spread: float = 0.18         # 빛 실 가닥 사이 벌림 (작을 때 뭉쳐 보이지 않게)


# ---------------------------------------------------------------- 크기 규칙 (overlay 가 목표 크기로 씀)
NOTCH_W, NOTCH_H = 196, 40  # GPT 목업은 46, '작게'를 지키려고 40
EXP_W = 460
POP_W, POP_H = 352, 260
SHADOW = 18  # 팝업 그림자 여백


STRAND_SPREAD = 0.18   # 작은 노치에서 빛 실 가닥이 한 줄로 뭉쳐 보이지 않게 벌리는 정도
SIZE_MIN, SIZE_MAX = 0.8, 2.0   # 설정 창 '작은 노치 크기' 범위
SIZE_DEFAULT = 1.35              # 작은 노치 기본 크기 (B안)
FX_W, FX_H, FX_SIZE = 184, 44, 28   # 아하: 구 지름 28, 중심 왼쪽 26·세로 22, 글자 왼쪽 50   # 빛 구슬 모양일 때 노치 크기와 구슬 지름


def is_fx(v: View) -> bool:
    import notch_fx
    return v.look in notch_fx.FX_LOOKS


def is_wave(v: View) -> bool:
    import notch_fx
    return notch_fx.is_wave(v.look)


def notch_target(v: View) -> tuple[float, float]:
    if v.state in ("hidden", "hiding"):
        return NOTCH_W * 0.6, 0
    if is_fx(v) and not (v.reply or (v.user_text if v.state == "thinking" else "")) \
            and v.state not in ("alert", "error"):
        return FX_W * v.size, FX_H * v.size
    body = v.reply or (v.user_text if v.state == "thinking" else "")
    if body:
        n = len(wrap(body, font(16), EXP_W - 52, 3))
        quote = 22 if (v.user_text and v.reply) else 0
        return EXP_W, _head(v, 1.0) + 6 + quote + n * 24 + 18
    if v.state in ("alert", "error"):
        return 300, _head(v, 1.0) + 4
    return NOTCH_W, NOTCH_H


def _k(v: View) -> float:
    """지금 그릴 배율: 작은 노치면 v.size, 말이 펼쳐질수록 1 에 가까워짐 (펼친 노치 크기는 그대로)."""
    if v.size == 1.0 or not is_fx(v) or v.state in ("alert", "error"):
        return 1.0
    small = FX_W * v.size
    if v.w <= small or EXP_W <= small:
        return v.size
    f = min(1.0, (v.w - small) / (EXP_W - small))
    return v.size + (1.0 - v.size) * f


def _head(v: View, k: float | None = None) -> float:
    """노치 윗줄(구슬·제목 줄) 높이."""
    return FX_H * (_k(v) if k is None else k) if is_fx(v) else NOTCH_H


# ---------------------------------------------------------------- 상태 색 (빨간 깜빡임 없이)
# 예전엔 코랄 구슬이 시간에 맞춰 밝아졌다 어두워져서 '녹화 중' 빨간 불처럼 보였어요.
# 이제 구슬은 '소리'에만 반응하고(조용하면 가만히), 생각 중에는 깜빡이는 대신 고리가 천천히 돌아요.
WHITE_SOFT = (236, 236, 240, 255)
IDLE_DOT = (120, 120, 126, 255)
BLUE = (96, 165, 250, 255)
SILVER = (226, 230, 246, 255)
GREEN = (100, 232, 150, 255)      # 생각: 초록 (색약 친화 색)
VIOLET = GREEN
NOTCH_STYLES = {
    # 알림(카톡 등)=종 모양, 오류(마이크 문제 등)=호박색 느낌표. 호박색은 오류에만 씀 (아하 검토)
    "calm": {"listening": WHITE_SOFT, "thinking": CORAL, "speaking": CORAL, "alert": WHITE_SOFT, "error": AMBER,
             "idle": IDLE_DOT},
    "coral": {"listening": CORAL, "thinking": CORAL, "speaking": CORAL, "alert": CORAL, "error": AMBER, "idle": CORAL},
    "color": {"listening": BLUE, "thinking": GREEN, "speaking": CORAL, "alert": WHITE_SOFT, "error": AMBER,
              "idle": IDLE_DOT},
}
STYLE_NAMES = [
    ("calm", "차분하게 · 흰빛으로 듣고 코랄로 대답 (추천)"),
    ("coral", "코랄 그대로 · 깜빡임만 없앰"),
    ("color", "상태별 색 · 파랑 듣기, 초록 생각, 코랄 대답"),
]


def orb_color(style: str, state: str) -> tuple:
    pal = NOTCH_STYLES.get(style) or NOTCH_STYLES["calm"]
    return pal.get(state if state in pal else "idle", pal["idle"])


def _mix(a, b, f: float) -> tuple:
    return tuple(int(a[k] + (b[k] - a[k]) * f) for k in range(3)) + (255,)


# ---------------------------------------------------------------- 작은 부품
@lru_cache(maxsize=128)
def _glow(rgba: tuple, gr: float, blur: float) -> Image.Image:
    pad = int(gr + blur * 3 + 2)
    g = Image.new("RGBA", (pad * 2, pad * 2), (0, 0, 0, 0))
    ImageDraw.Draw(g).ellipse([pad - gr, pad - gr, pad + gr, pad + gr], fill=rgba)
    return g.filter(ImageFilter.GaussianBlur(blur))


def _orb(d: ImageDraw.ImageDraw, layer: Image.Image, cx: float, cy: float, v: View, r: float = 7.0) -> None:
    """왼쪽 구슬. 늘 같은 크기·밝기(깜빡임 없음). 생각=고리가 천천히 돎, 알림=종, 오류=호박색 느낌표."""
    s = SS * v.scale
    t = v.t
    col = tuple(v.orb) if v.orb else orb_color(v.style, v.state)
    col = tuple(int(c) for c in col[:3]) + (255,)
    if v.state == "thinking":
        # 옅은 고리 + 천천히 도는 밝은 호(弧). 길이가 숨 쉬듯 늘었다 줄어서 '돌아가는 중'으로 읽힘
        rr = (r - 0.2) * s
        w = max(2, int(2.6 * s))
        box = [cx * s - rr, cy * s - rr, cx * s + rr, cy * s + rr]
        d.ellipse(box, outline=_mix(col, BLACK, 0.66), width=w)
        rot = (t * 300) % 360
        span = 70 + 90 * (math.sin(t * 2.2) + 1) / 2
        d.arc(box, rot, rot + span, fill=col, width=w)
        return
    cx, cy = cx * s, cy * s
    if v.state == "idle":
        rr = (r - 2.2) * s
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=col)
        return
    if v.state == "alert":
        _bell(d, cx, cy, r * s, col)
        return
    # 구슬은 크기·밝기 고정. 목소리는 오른쪽 막대만 따라 움직임 (아하: 왼쪽까지 빛나면 녹화등처럼 보임)
    if v.state in ("speaking", "error"):
        glow = _glow(col[:3] + (40,), (r + 3) * s, 4 * s)  # 아주 옅게, 늘 같은 세기 (Gemini: 빛 줄이기)
        pad = glow.width // 2
        layer.alpha_composite(glow, (int(cx) - pad, int(cy) - pad))
    rr = (r - 0.6) * s
    d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=col)
    if v.state == "error":
        # 느낌표: 짧은 막대 + 점 (어두운 색으로 뚫어 그림)
        w = 1.5 * s
        d.rounded_rectangle([cx - w, cy - 3.9 * s, cx + w, cy + 0.9 * s], radius=w, fill=BLACK)
        d.ellipse([cx - w, cy + 2.0 * s, cx + w, cy + 2.0 * s + 2 * w], fill=BLACK)


def _bell(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, col: tuple) -> None:
    """작은 종 모양 (알림). r 은 구슬 반지름과 같은 크기."""
    k = r / 7.0
    top, bottom = cy - 7.1 * k, cy + 1.9 * k
    # 몸통: 위는 둥글고 아래로 갈수록 넓어지는 종
    d.chord([cx - 4.4 * k, top, cx + 4.4 * k, top + 8.8 * k], 180, 360, fill=col)
    d.polygon([(cx - 4.4 * k, top + 4.4 * k), (cx + 4.4 * k, top + 4.4 * k),
               (cx + 6.0 * k, bottom), (cx - 6.0 * k, bottom)], fill=col)
    d.rounded_rectangle([cx - 6.6 * k, bottom - 0.6 * k, cx + 6.6 * k, bottom + 1.4 * k], radius=1.0 * k, fill=col)
    # 추
    d.ellipse([cx - 1.6 * k, bottom + 2.0 * k, cx + 1.6 * k, bottom + 5.2 * k], fill=col)


def _bars(d: ImageDraw.ImageDraw, x_right: float, cy: float, v: View) -> None:
    """오른쪽 소리 막대 5개 (둥근 끝). 조용하면 작은 점으로 가만히."""
    s = SS * v.scale
    t = v.t
    if v.state == "listening":
        lvl = min(1.0, v.level * 1.4)
    elif v.state == "speaking":
        lvl = 0.3 + 0.5 * min(1.0, v.level)
    else:
        lvl = 0.0
    lit = v.state in ("listening", "speaking")
    tint = tuple(v.orb) if v.orb else orb_color(v.style, v.state)
    for i in range(5):
        wob = (math.sin(t * 8.5 + i * 1.25) + 1) / 2
        hgt = 3.2 + 15 * lvl * (0.35 + 0.65 * wob) * (1 - abs(i - 2) * 0.16)
        x = x_right - (4 - i) * 6.5
        col = FG if lit else DIM
        if v.state == "speaking" and i in (1, 2, 3):
            col = _mix(tint, (255, 255, 255), 0.25)
        w = 3.2
        d.rounded_rectangle([(x - w / 2) * s, (cy - hgt / 2) * s, (x + w / 2) * s, (cy + hgt / 2) * s],
                            radius=w / 2 * s, fill=col)


def _notch_shape(d: ImageDraw.ImageDraw, w: float, h: float, s: float, ear: float = 9.0) -> None:
    """화면 위 끝에 붙은 노치. 위쪽 양옆은 바깥으로 휘어지는 '어깨', 아래는 크게 둥글게."""
    r = min(h / 2, 20)
    ew = ear
    # 몸통 (어깨 폭만큼 안쪽)
    d.rounded_rectangle([ew * s, -r * s, (w - ew) * s, h * s], radius=r * s, fill=BLACK)
    # 어깨: 위 모서리 바깥쪽 오목한 곡선
    for x0, flip in ((0, False), (w - ew, True)):
        sq = [x0 * s, 0, (x0 + ew) * s, ew * s]
        d.rectangle(sq, fill=BLACK)
        cx = x0 if not flip else x0 + ew
        d.ellipse([(cx - ew) * s, 0, (cx + ew) * s, 2 * ew * s], fill=(0, 0, 0, 0))


# ---------------------------------------------------------------- 노치
def render_notch(v: View) -> Image.Image:
    s = SS * v.scale
    W, H = max(1, int(v.w * s)), max(1, int(v.h * s))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if v.h < 2:
        return img.resize((max(1, int(v.w * v.scale)), 1))
    d = ImageDraw.Draw(img)
    _notch_shape(d, v.w, v.h, s)
    ear = 9.0
    if v.h >= 20 and is_fx(v):
        k = _k(v)
        cy = min(FX_H * k / 2, v.h / 2)
        _fx(img, v, 31 * k, cy, s, k=k)
    elif v.h >= 20:
        cy = min(NOTCH_H / 2 + 1, v.h / 2)
        _orb(d, img, ear + 18, cy, v)
        d = ImageDraw.Draw(img)
        _bars(d, v.w - ear - 16, cy, v)
    out = img.resize((max(1, int(v.w * v.scale)), max(1, int(v.h * v.scale))), Image.LANCZOS)
    _notch_text(out, v)
    return out


def _fx_cols(v: View):
    import notch_fx
    if v.orb and len(v.orb) >= 6:
        return tuple(v.orb[:3]), tuple(v.orb[3:6])
    return notch_fx.colors(v.state if v.state not in ("hidden", "hiding") else "idle")


def _fx(img: Image.Image, v: View, cx: float, cy: float, s: float, clip: bool = True,
        right_x: float | None = None, k: float = 1.0) -> None:
    """빛 구슬(또는 빛 실)을 노치 안에 그림. 노치 밖으로 번지는 빛은 잘라 냄."""
    import notch_fx
    st = v.state if v.state not in ("hidden", "hiding") else "idle"
    cols = _fx_cols(v)
    if notch_fx.is_wave(v.look) and st == "error":
        # 오류: 왼쪽 느낌표 + 오른쪽 멈춘 선 (색뿐 아니라 모양·움직임으로도 알 수 있게)
        mark = notch_fx.draw(v.look, st, v.level, v.t, FX_SIZE, cols, v.born, s)
        line = notch_fx.still_line(FX_SIZE, cols, s)
        x2 = (right_x if right_x is not None else v.w - 9 - max(34.0, line.width / s / 2 - 6)) * s
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        layer.alpha_composite(mark, (int(cx * s - mark.width / 2), int(cy * s - mark.height / 2)))
        layer.alpha_composite(line, (int(x2 - line.width / 2), int(cy * s - line.height / 2)))
        if clip:
            from PIL import ImageChops
            layer.putalpha(ImageChops.multiply(layer.getchannel("A"), img.getchannel("A")))
        img.alpha_composite(layer)
        return
    if notch_fx.is_wave(v.look) and st != "error":
        # 왼쪽엔 상태 색 작은 빛, 오른쪽엔 선 물결 (예전 막대 자리)
        notch_fx._paste_glow(img, cx * s, cy * s, notch_fx._mix(cols[0], (255, 255, 255), 0.3), 7 * s * k)
        em = notch_fx.draw(v.look, st, v.level, v.t, FX_SIZE * k, cols, v.born, s, spread=v.spread)
        half = em.width / s / 2
        x = (right_x if right_x is not None else v.w - 9 * k - max(34.0 * k, half - 6 * k)) * s
    else:
        # 원형 파형은 고리 안이 비어 있어 같은 지름이면 작아 보임 → 조금 크게 (노치 높이 44 안)
        size = FX_SIZE * 1.2 if v.look in notch_fx.CIRCLES else FX_SIZE
        em = notch_fx.draw(v.look, st, v.level, v.t, size, cols, v.born, s)
        x = cx * s
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    layer.alpha_composite(em, (int(x - em.width / 2), int(cy * s - em.height / 2)))
    if clip:
        mask = img.getchannel("A")
        from PIL import ImageChops
        layer.putalpha(ImageChops.multiply(layer.getchannel("A"), mask))
    img.alpha_composite(layer)


def _fade(col, a: float):
    return col[:3] + (int(col[3] * max(0.0, min(1.0, a))),)


def _notch_text(img: Image.Image, v: View) -> None:
    sc = v.scale
    d = ImageDraw.Draw(img)
    ear = 9.0
    fx = is_fx(v)
    head = _head(v)
    k = _k(v)
    cy = min(head / 2 + (0 if fx else 1), v.h / 2)
    label = STATE_LABEL.get(v.state, "")
    a = v.text_alpha
    if v.h < head + 8:
        # 작은 노치: 상태 글자 (빛 구슬이면 구슬 오른쪽, 아니면 가운데)
        if label and v.w > 150 and v.h > 24:
            f = font(int(12 * sc * k))
            tw = text_w(label, f)
            if fx:
                x = (54 if not is_wave(v) else 44) * sc * k
            else:
                x = img.width / 2 - tw / 2
            d.text((x, cy * sc), label, font=f, fill=_fade(LABEL if fx else SUB, a), anchor="lm")
        return
    ft = font(int(14 * sc * k), True)
    x0 = ((54 if not is_wave(v) else 44) * k if fx else ear + 34) * sc
    d.text((x0, cy * sc), "클로드", font=ft, fill=_fade(FG, a), anchor="lm")
    if label:
        d.text((x0 + text_w("클로드", ft) + 8 * sc, cy * sc), label, font=font(int(12 * sc)),
               fill=_fade(SUB, a), anchor="lm")
    y = (head + 6) * sc
    inner = (v.w - 52) * sc
    px = (ear + 18) * sc  # GPT 목업: 안쪽 여백 18
    if v.user_text and v.reply:
        fq = font(int(12 * sc))
        q = wrap("“" + v.user_text + "”", fq, inner, 1)
        if q:
            d.text((px, y), q[0], font=fq, fill=_fade(SUB, a))
        y += 22 * sc
    body = v.reply or v.user_text
    fb = font(int(16 * sc))
    for line in wrap(body, fb, inner, 3):
        if y + 19 * sc > img.height:
            break
        d.text((px, y), line, font=fb, fill=_fade(FG if v.reply else SUB, a))
        y += 24 * sc


# ---------------------------------------------------------------- 팝업
@lru_cache(maxsize=4)
def _popup_shadow(scale: float) -> Image.Image:
    s = SS * scale
    W, H = int((POP_W + 2 * SHADOW) * s), int((POP_H + 2 * SHADOW) * s)
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([SHADOW * s, (SHADOW + 6) * s, (SHADOW + POP_W) * s,
                                          (SHADOW + POP_H + 6) * s], radius=28 * s, fill=(0, 0, 0, 150))
    sh = sh.filter(ImageFilter.GaussianBlur(12 * s))
    return sh.resize((int((POP_W + 2 * SHADOW) * scale), int((POP_H + 2 * SHADOW) * scale)), Image.LANCZOS)


def render_popup(v: View) -> Image.Image:
    """그림자 포함 크기: (POP_W + 2*SHADOW) x (POP_H + 2*SHADOW)."""
    sc = v.scale
    s = SS * sc
    card = Image.new("RGBA", (int(POP_W * s), int(POP_H * s)), (0, 0, 0, 0))
    d = ImageDraw.Draw(card)
    d.rounded_rectangle([0, 0, POP_W * s - 1, POP_H * s - 1], radius=28 * s, fill=CARD, outline=CARD_LINE,
                        width=max(1, int(s)))
    if is_fx(v):
        _fx(card, v, 28, 26, s, clip=False, right_x=POP_W - 70)
    else:
        _orb(d, card, 26, 26, v, r=6.5)
        d = ImageDraw.Draw(card)
        _bars(d, POP_W - 48, 26, v)
    d = ImageDraw.Draw(card)
    # 닫기(노치로 돌아가기) 버튼
    cx, cy, cr = POP_W - 22, 26, 11
    d.ellipse([(cx - cr) * s, (cy - cr) * s, (cx + cr) * s, (cy + cr) * s], fill=(40, 40, 44, 255))
    k = 3.6
    for a1, b1, a2, b2 in ((-k, -k, k, k), (-k, k, k, -k)):
        d.line([(cx + a1) * s, (cy + b1) * s, (cx + a2) * s, (cy + b2) * s], fill=SUB, width=int(1.6 * s))
    # 손잡이 (끌 수 있다는 표시)
    d.rounded_rectangle([(POP_W / 2 - 16) * s, 7 * s, (POP_W / 2 + 16) * s, 10 * s], radius=2 * s,
                        fill=(58, 58, 62, 255))
    card = card.resize((int(POP_W * sc), int(POP_H * sc)), Image.LANCZOS)
    out = _popup_shadow(sc).copy()
    out.alpha_composite(card, (int(SHADOW * sc), int(SHADOW * sc)))
    ox, oy = SHADOW, SHADOW

    # 글자
    d = ImageDraw.Draw(out)
    ft = font(int(14 * sc), True)
    tx = ox + (52 if is_fx(v) and not is_wave(v) else 42)
    d.text((tx * sc, (oy + 26) * sc), "클로드", font=ft, fill=FG, anchor="lm")
    st = v.state if v.state not in ("hidden", "hiding") else "idle"
    lab = STATE_LABEL.get(st, "")
    if st != "idle":
        d.text((tx * sc + text_w("클로드", ft) + 8 * sc, (oy + 26) * sc), lab, font=font(int(12 * sc)),
               fill=SUB, anchor="lm")
    d.line([(ox + 16) * sc, (oy + 48) * sc, (ox + POP_W - 16) * sc, (oy + 48) * sc], fill=(34, 34, 38, 255),
           width=max(1, int(sc)))

    items = list(v.history)
    if v.user_text and (not items or items[-1][0] != v.user_text):
        items.append((v.user_text, v.reply))
    fb, fu = font(int(15 * sc)), font(int(13 * sc))
    y = (oy + POP_H - 16) * sc
    top = (oy + 58) * sc
    inner = (POP_W - 48) * sc
    for user, reply in reversed(items[-6:]):
        rl = wrap(reply, fb, inner, 4) if reply else []
        ul = wrap(user, fu, inner * 0.8, 2) if user else []
        rh = len(rl) * 21 * sc
        uh = (len(ul) * 18 + 14) * sc if ul else 0
        block = rh + uh + 12 * sc  # GPT 목업: 요소 간격 12
        if y - block < top:
            break
        y -= block
        yy = y
        if ul:
            bw = max(text_w(line, fu) for line in ul) + 22 * sc
            bx1 = (ox + POP_W - 16) * sc
            d.rounded_rectangle([bx1 - bw, yy, bx1, yy + uh - 4 * sc], radius=12 * sc, fill=BUBBLE)
            ty = yy + 5 * sc
            for line in ul:
                d.text((bx1 - bw + 11 * sc, ty), line, font=fu, fill=FG)
                ty += 18 * sc
            yy += uh
        for line in rl:
            d.text(((ox + 18) * sc, yy), line, font=fb, fill=FG)
            yy += 21 * sc
    if not items:
        msg = "“클로드”라고 부르면 여기에 대화가 보여요"
        f = font(int(12.5 * sc))
        d.text(((ox + POP_W / 2) * sc, (oy + POP_H / 2 + 16) * sc), msg, font=f, fill=SUB, anchor="mm")
        f2 = font(int(11 * sc))
        d.text(((ox + POP_W / 2) * sc, (oy + POP_H - 20) * sc), "맨 위로 끌어 올리면 다시 노치가 돼요",
               font=f2, fill=DIM, anchor="mm")
    return out


# ---------------------------------------------------------------- 미리보기 그림 (설명서용)
def _desktop(w: int, h: int) -> Image.Image:
    """밝은 바탕화면 비슷한 배경 (그라데이션)."""
    bg = Image.new("RGB", (w, h))
    px = bg.load()
    for y in range(h):
        for x in range(0, w):
            t = x / w
            u = y / h
            r = int(70 + 60 * t + 30 * u)
            g = int(90 + 40 * (1 - t) + 20 * u)
            b = int(140 + 60 * (1 - u))
            px[x, y] = (r, g, b)
    return bg.convert("RGBA")


def preview_sheet(path: str) -> None:
    """상태별 노치와 팝업을 한 장에 모은 미리보기."""
    scale = 1.0
    states = [
        ("부르는 순간 (듣는 중)", View(state="listening", level=0.6, t=0.4)),
        ("생각 중", View(state="thinking", user_text="내일 서울 날씨 어때?", t=0.3)),
        ("대답하는 중 (아래로 펼쳐짐)", View(state="speaking", user_text="내일 서울 날씨 어때?", level=0.5, t=0.7,
                                    reply="내일 서울은 맑고 낮 기온은 4도까지 올라가요. 아침엔 영하 6도라 따뜻하게 입으세요.")),
        ("알림", View(state="alert", reply="민수님, 알림이에요. 빨래 꺼내기.", t=0.2)),
    ]
    W = 1280
    rows = []
    for title, v in states:
        v.scale = scale
        v.w, v.h = notch_target(v)
        rows.append((title, render_notch(v)))
    pv = View(mode="popup", state="speaking", level=0.4, t=0.6, scale=scale,
              history=[("유튜브 켜줘", "유튜브 열었어요."), ("볼륨 좀 줄여줘", "소리 줄였어요.")],
              user_text="5분 뒤에 라면 알려줘", reply="5분 뒤, 오후 2시 35분에 알려 드릴게요.")
    pop = render_popup(pv)
    H = 60 + sum(max(110, r.height + 70) for _, r in rows) + 40
    H = max(H, pop.height + 160)
    sheet = _desktop(W, H)
    d = ImageDraw.Draw(sheet)
    d.text((40, 24), "클로드 음성비서 - 화면 미리보기", font=font(22, True), fill=(255, 255, 255, 255))
    y = 80
    for title, im in rows:
        # 화면 위쪽 끝을 흉내 내는 검은 띠 없이, 화면 맨 위에 붙은 모습처럼 보이게 얇은 선 표시
        cx = 420
        d.line([(cx - 300, y), (cx + 300, y)], fill=(255, 255, 255, 70), width=1)
        d.text((cx - 300, y - 22), title, font=font(14, True), fill=(255, 255, 255, 230))
        sheet.alpha_composite(im, (int(cx - im.width / 2), y))
        y += max(110, im.height + 70)
    px, py = 860, 90
    d.text((px + SHADOW, py - 30), "끌어 내리면 팝업 창", font=font(14, True), fill=(255, 255, 255, 230))
    sheet.alpha_composite(pop, (px - 10, py))
    sheet.convert("RGB").save(path, quality=95)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "preview.png"
    preview_sheet(out)
    print("saved", out)
