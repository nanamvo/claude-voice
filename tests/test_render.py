import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import render as R  # noqa: E402


def test_notch_states_render():
    for st in ("listening", "thinking", "speaking", "alert"):
        v = R.View(state=st, user_text="내일 날씨?", reply="맑아요." if st != "thinking" else "")
        v.w, v.h = R.notch_target(v)
        img = R.render_notch(v)
        assert img.size == (int(v.w), int(v.h))
        assert img.getpixel((img.width // 2, 2))[3] == 255  # 위쪽 가운데는 꽉 찬 검정


def test_notch_grows_with_reply_and_hides():
    small = R.notch_target(R.View(state="listening"))
    big = R.notch_target(R.View(state="speaking", reply="아주 긴 대답 " * 20))
    assert big[0] > small[0] and big[1] > small[1]
    assert R.notch_target(R.View(state="hiding"))[1] == 0


def test_popup_render_and_scale():
    for sc in (1.0, 1.5):
        img = R.render_popup(R.View(mode="popup", state="idle", scale=sc, history=[("유튜브 켜줘", "열었어요.")]))
        assert img.size == (int((R.POP_W + 2 * R.SHADOW) * sc), int((R.POP_H + 2 * R.SHADOW) * sc))
        assert img.getpixel((0, 0))[3] == 0  # 바깥 모서리는 투명


def test_wrap_ellipsis():
    f = R.font(15)
    lines = R.wrap("가나다라마바사 " * 40, f, 200, 2)
    assert len(lines) == 2 and lines[-1].endswith("…")


def test_no_time_blink_when_quiet():
    """조용할 땐 시간이 흘러도 노치가 똑같아야 한다 (깜빡임 없음).
    대답하는 중엔 오른쪽 막대만 말소리처럼 움직이고 구슬은 그대로라 여기선 뺀다."""
    for st in ("listening", "alert", "idle"):
        a = R.View(state=st, t=0.3, level=0.0, look="simple")
        b = R.View(state=st, t=1.7, level=0.0, look="simple")
        a.w, a.h = R.notch_target(a)
        b.w, b.h = a.w, a.h
        assert R.render_notch(a).tobytes() == R.render_notch(b).tobytes(), st


def test_notch_styles_have_every_state():
    for name, _label in R.STYLE_NAMES:
        for st in ("listening", "thinking", "speaking", "alert", "idle"):
            c = R.orb_color(name, st)
            assert len(c) == 4
    # 알 수 없는 스타일은 기본(차분하게)으로
    assert R.orb_color("없음", "listening") == R.orb_color("calm", "listening")


def _glow_sum(img):
    return sum(img.convert("RGB").tobytes())


def test_fx_looks_move_but_do_not_blink():
    """빛 구슬은 돌면서 움직이지만, 조용할 땐 밝기가 깜빡이듯 오르내리지 않아야 함 (±15% 안)."""
    for look in ("sphere", "rings", "strands", "ripple", "ribbon", "aurora", "burst", "loops", "silk"):
        sums = []
        for k in range(12):
            v = R.View(state="listening", t=0.5 + k * 0.37, level=0.0, look=look)
            v.w, v.h = R.notch_target(v)
            sums.append(_glow_sum(R.render_notch(v)))
        lo, hi = min(sums), max(sums)
        assert hi <= lo * 1.15, (look, lo, hi)


def test_fx_reacts_to_voice_and_fits_notch():
    import notch_fx
    for look in ("sphere", "rings", "strands", "ripple", "ribbon", "aurora", "burst", "loops", "silk"):
        quiet = notch_fx.draw(look, "listening", 0.0, 1.0, 32)
        loud = notch_fx.draw(look, "listening", 1.0, 1.0, 32)
        if notch_fx.is_wave(look):   # 선 물결은 밝기보다 물결 높이로 반응
            def height(img):
                box = img.getchannel("A").point(lambda a: 255 if a > 60 else 0).getbbox()
                return box[3] - box[1] if box else 0
            assert height(loud) > height(quiet) * 1.3, look
        else:
            assert _glow_sum(loud) > _glow_sum(quiet) * 1.1, look
        v = R.View(state="speaking", t=1.0, level=0.8, look=look)
        v.w, v.h = R.notch_target(v)
        img = R.render_notch(v)
        # 노치 밖(위쪽 양옆 투명한 곳)으로 빛이 새지 않음
        assert img.getpixel((0, img.height - 1))[3] == 0, look


def test_fx_state_colors():
    import notch_fx
    assert notch_fx.colors("speaking")[0][0] > notch_fx.colors("speaking")[0][2]   # 금빛
    assert notch_fx.colors("listening")[0][2] > notch_fx.colors("listening")[0][0]  # 파랑
    assert {k for k, _ in notch_fx.LOOKS} == {"sphere", "rings", "strands", "ripple", "ribbon", "aurora", "burst", "loops", "silk", "simple"}


def test_circle_looks_neon_stays_in_state_hue():
    """원형 파형의 네온 그라데이션: 금빛이 초록 쪽으로, 파랑이 노랑 쪽으로 가지 않음."""
    import colorsys
    import notch_fx
    for st, lo, hi in (("speaking", -0.12, 0.16), ("listening", 0.50, 0.85)):
        h_c, d_c = notch_fx.colors(st)
        for k in range(24):
            r, g, b = notch_fx._neon(h_c, d_c, k / 24 * 6.283, 1.0)
            h = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)[0]
            h = h - 1 if h > 0.9 else h
            assert lo <= h <= hi, (st, k, h)


def test_strands_is_default_and_states_differ():
    """노치는 빛 실(지난 시안 모양)이 기본. 듣기·생각·말하기가 색으로 구분돼야 함."""
    import config
    import notch_fx
    assert config.load_defaults()["notch_look"] == "strands"
    imgs = {st: notch_fx.draw("strands", st, 0.6, 1.3, notch_fx.FX_SIZE if hasattr(notch_fx, "FX_SIZE") else 28)
            for st in ("listening", "thinking", "speaking")}
    def hue(im):
        import colorsys
        px = [p for p in im.getdata() if p[3] > 120]
        r = sum(p[0] for p in px) / len(px); g = sum(p[1] for p in px) / len(px); b = sum(p[2] for p in px) / len(px)
        return colorsys.rgb_to_hls(r / 255, g / 255, b / 255)[0]
    hs = {k: hue(v) for k, v in imgs.items()}
    assert abs(hs["listening"] - hs["speaking"]) > 0.2 and abs(hs["thinking"] - hs["speaking"]) > 0.2
    # 듣기(파랑)와 생각(초록)도 색상으로 갈려야 함
    assert abs(hs["listening"] - hs["thinking"]) > 0.1


def test_old_saved_look_follows_new_default(tmp_path, monkeypatch):
    import json
    import config
    monkeypatch.setattr(config, "settings_path", lambda: tmp_path / "settings.json")
    (tmp_path / "settings.json").write_text(json.dumps({"notch_look": "sphere"}), encoding="utf-8")
    assert config.load_settings()["notch_look"] == "strands"
    (tmp_path / "settings.json").write_text(json.dumps({"notch_look": "silk", "notch_look_chosen": True}),
                                            encoding="utf-8")
    assert config.load_settings()["notch_look"] == "silk"


def test_ribbon_and_aurora_states_differ_too():
    """리본·오로라도 상태별 색·움직임이 같아야 함 (색이 헷갈려도 생각 중은 빛 한 점이 흐름)."""
    import colorsys
    import notch_fx
    def hue(im):
        px = [p for p in im.getdata() if p[3] > 120]
        r = sum(p[0] for p in px) / len(px); g = sum(p[1] for p in px) / len(px); b = sum(p[2] for p in px) / len(px)
        return colorsys.rgb_to_hls(r / 255, g / 255, b / 255)[0]
    def brightest_x(look, t):
        im = notch_fx.draw(look, "thinking", 0, t, 28)
        return max(((sum(im.getpixel((x, y))[:3]) * im.getpixel((x, y))[3], x)
                    for x in range(im.width) for y in range(im.height)))[1]
    for look in ("ribbon", "aurora"):
        H = {st: hue(notch_fx.draw(look, st, 0.6, 1.3, 28)) for st in ("listening", "thinking", "speaking")}
        assert abs(H["thinking"] - H["listening"]) > 0.1 and abs(H["thinking"] - H["speaking"]) > 0.2
        assert abs(brightest_x(look, 0.2) - brightest_x(look, 0.9)) > 6
