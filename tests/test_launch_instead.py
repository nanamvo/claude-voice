"""화면을 뒤지기 전에 설치된 프로그램·게임 이름이면 바로 켜기 (지훈 2026-12-14 '더지랜드 틀어서')."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import app_finder  # noqa: E402
import commands  # noqa: E402
import notch_fx  # noqa: E402

ITEMS = [app_finder.Entry("더지랜드 26.3", "curseforge-instance:C:/x", "curseforge"),
         app_finder.Entry("Minecraft Launcher", "a", "shortcut"),
         app_finder.Entry("Downloads", "b", "shortcut"),
         app_finder.Entry("Dragon Nest", "c", "steam")]


def test_cut_off_endings_open_app():
    for t in ("더지랜드 틀어서", "더즈랜드 열어 주세요", "더지랜드 켜서"):
        i = commands.parse(t, {})
        assert i.kind == "open_app", t
        assert commands.is_sure(t, i)


def test_misheard_instance_name_is_sure(monkeypatch):
    monkeypatch.setattr(app_finder, "index", lambda wait=False: ITEMS)
    monkeypatch.setattr(app_finder, "remembered", lambda s: None)
    for spoken in ("더즈랜드", "더지랜드", "더질랜드", "터지랜드"):
        f = app_finder.resolve(spoken, None, use_ai=False)
        assert f.entry is ITEMS[0] and f.sure, spoken


def test_listening_reacts_to_voice():
    quiet = notch_fx.draw("strands", "listening", 0.0, 0.3, 40, ss=2)
    loud = notch_fx.draw("strands", "listening", 0.6, 0.3, 40, ss=2)

    def height(img):
        box = img.getchannel("A").point(lambda v: 255 if v > 40 else 0).getbbox()
        return box[3] - box[1]
    assert height(loud) > height(quiet) * 2
