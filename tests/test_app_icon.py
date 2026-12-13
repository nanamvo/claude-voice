import os
import sys

import pytest

pytest.importorskip("tkinter")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
CFG = os.path.join(os.path.dirname(__file__), "..", "config")


def _lit(im):
    return [p for p in im.convert("RGBA").getdata() if p[3] > 200 and p[0] > 120 and p[0] >= p[2]]


def test_icon_is_gold_strand_on_dark_square():
    import app_icon
    im = app_icon.make(256)
    assert im.size == (256, 256)
    assert im.getpixel((0, 0))[3] == 0                       # 둥근 모서리 바깥은 투명
    c = im.getpixel((128, 30))
    assert c[3] == 255 and max(c[:3]) < 40                   # 설정 창 메뉴와 같은 어두운 바탕
    assert len(_lit(im)) > 300                               # 금빛 빛 실


def test_small_icon_lines_stay_visible():
    import app_icon
    for s in (16, 24, 32):
        assert len(_lit(app_icon.make(s))) >= s // 2, s      # 작은 크기에서도 선이 사라지지 않음


def test_strands_are_smooth_not_stairs():
    """자글자글한 계단 대신 부드러운 가장자리: 중간 밝기 픽셀이 충분히 있어야 함."""
    import notch_fx
    im = notch_fx.draw("strands", "speaking", 0.5, 1.3, 30, ss=4.0)
    a = [p[3] for p in im.getdata()]
    mid = sum(1 for v in a if 30 < v < 220)
    full = sum(1 for v in a if v >= 220)
    assert mid > full


def test_shipped_icon_files():
    from PIL import Image
    ico = Image.open(os.path.join(CFG, "icons", "아이콘빛실.ico"))
    assert {(16, 16), (24, 24), (32, 32), (48, 48), (256, 256)} <= set(ico.info["sizes"])
    assert os.path.exists(os.path.join(CFG, "icons", "아이콘빛실_tray.png"))
    import json
    assert json.load(open(os.path.join(CFG, "settings.default.json"), encoding="utf-8"))["app_icon"] == "빛실"


def test_refresh_once(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_VOICE_DATA", str(tmp_path))
    import install_tools
    from config import load_settings, save_settings
    s = load_settings(); s["app_icon"] = "1"; save_settings(s)
    assert install_tools.refresh_icons_if_needed() is True
    s = load_settings()
    assert s["app_icon"] == "빛실" and s["icon_applied"] == install_tools.ICON_VERSION
    assert install_tools.refresh_icons_if_needed() is False   # 두 번째부터는 아무것도 안 함
    assert install_tools._icon().endswith("아이콘빛실.ico")
