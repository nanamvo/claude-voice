"""앱 아이콘 = 설정 창 왼쪽 위 로고(노치와 같은 금빛 '빛 실')를 그대로 씀.

2026-12-14 지훈님: "일관성이 없잖아, 일관성." → 새로 그리지 않고 노치·설정 로고와 한 세트로.
같은 모양(notch_fx 빛 실, 로고와 같은 순간 LOGO_T)·같은 금빛·같은 바탕(설정 창 왼쪽 메뉴 색).
작은 크기(16·24·32px)에서만 선을 조금 굵게 해서 뭉개지지 않게 함.
"""
from __future__ import annotations

from PIL import Image, ImageDraw

BG = (14, 14, 16)          # settings_gui.SIDEBAR (#0e0e10) — 로고 바탕과 같은 색
EDGE = (48, 48, 54)        # settings_gui.BORDER 쪽 머리카락 테두리
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


# 작은 크기에서만 선 굵기 배수 (모양·색은 그대로)
THICK = {16: 3.0, 20: 2.6, 24: 2.2, 32: 1.8, 40: 1.45, 48: 1.3}


def _strands(width_px: int, thick: float = 1.0, t: float | None = None):
    """설정 로고와 같은 빛 실을, 잘라낸 폭이 width_px 보다 크게 그려서 돌려줌 (늘리지 않고 줄이기만 → 매끈함)."""
    import notch_fx
    from settings_gui import LOGO_T
    size = 30
    ss = max(4.0, width_px / (size * 1.5) + 1)
    img = notch_fx.draw("strands", "speaking", 0.5, LOGO_T if t is None else t, size, ss=ss, thick=thick)
    R = size * ss * 0.5
    cx, cy = img.width / 2, img.height / 2
    span = min(img.width * 0.48, R * 1.45)
    # 설정 로고와 같은 자르기
    return img.crop((int(cx - span - R * 0.08), int(cy - R * 0.62), int(cx + span + R * 0.08), int(cy + R * 0.62)))


def make(size: int = 256, thick: float | None = None) -> Image.Image:
    """정사각 앱 아이콘 한 장 (RGBA). 큰 캔버스에 그려서 고품질로 줄임.
    thick: 선 굵기 배수 (없으면 크기에 맞춰 THICK 표)."""
    big = 1024
    small = size <= 32
    pad = 0.06 if not small else 0.02       # 작을 땐 바깥 여백을 줄여 그림을 크게
    w = int(big * (0.80 if not small else 0.90))
    st = _strands(w, THICK.get(size, 1.0) if thick is None else thick)
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = int(big * (0.225 if not small else 0.2))
    o = int(big * pad)
    d.rounded_rectangle([o, o, big - o - 1, big - o - 1], radius=r, fill=BG + (255,),
                        outline=EDGE + (255,) if size >= 48 else None, width=max(1, big // 128))
    h = int(w * st.height / st.width)
    s2 = st.convert("RGBa").resize((w, h), Image.LANCZOS).convert("RGBA")
    layer = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    layer.alpha_composite(s2, ((big - w) // 2, (big - h) // 2))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle([o, o, big - o - 1, big - o - 1], radius=r, fill=255)
    from PIL import ImageChops
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), mask))
    img.alpha_composite(layer)
    return img.convert("RGBa").resize((size, size), Image.LANCZOS).convert("RGBA")


NAME = "빛실"     # config/icons/아이콘빛실.ico·.png (새 이름이라 윈도우 아이콘 캐시에 옛 그림이 남지 않음)


def save(ico_path, png_path=None, tray_path=None) -> None:
    imgs = [make(s) for s in ICO_SIZES]
    imgs[-1].save(ico_path, format="ICO", sizes=[(s, s) for s in ICO_SIZES], append_images=imgs[:-1])
    if png_path:
        imgs[-1].save(png_path)
    if tray_path:
        # 알림 영역은 16~24px 로 줄여 보이므로 선을 굵게 한 64px 그림
        make(64, thick=THICK[24]).save(tray_path)


if __name__ == "__main__":
    from pathlib import Path
    d = Path(__file__).resolve().parent.parent / "config" / "icons"
    save(d / f"아이콘{NAME}.ico", d / f"아이콘{NAME}.png", d / f"아이콘{NAME}_tray.png")
    print("saved", d)
