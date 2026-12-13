import os
import sys

import pytest

pytest.importorskip("tkinter")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))


def test_logo_is_strand_on_sidebar():
    import settings_gui as g
    im = g.logo_image(g.LOGO_T, 1.25)
    assert im.size == (round(g.LOGO_W * 1.25), round(g.LOGO_H * 1.25))
    bg = tuple(int(g.SIDEBAR[i:i + 2], 16) for i in (1, 3, 5))
    assert im.getpixel((0, 0)) == bg                      # 모서리는 메뉴 바탕 그대로
    px = list(im.getdata())
    lit = [p for p in px if sum(p) > sum(bg) + 120]
    assert len(lit) > 20                                  # 빛 실이 실제로 그려짐
    assert all(p[0] >= p[2] for p in lit)                 # 금빛 (빨강 ≥ 파랑)


def test_only_save_is_white():
    import settings_gui as g
    assert g.COLORS["accent"].lower() == "#eceef2"
    assert g.COLORS["pick"] != g.COLORS["accent"]         # 고른 칸은 회색, 흰색은 저장 버튼만
    assert "보라" not in open(g.__file__, encoding="utf-8").read()


def test_logo_keeps_moving():
    import settings_gui as g
    a = g.logo_image(g.LOGO_T, 1.0)
    b = g.logo_image(g.LOGO_T + 1.0 * g.LOGO_PACE, 1.0)   # 1초 뒤
    assert a.tobytes() != b.tobytes()


def test_title_bar_colour_value():
    import settings_gui as g
    assert g._hex_ref("#112233") == 0x332211               # 윈도우는 BGR 순서
    if sys.platform != "win32":
        assert g.dark_title_bar(None, "#000000", "#ffffff", "#000000") is False
