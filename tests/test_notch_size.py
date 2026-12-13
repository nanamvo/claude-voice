import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import render as R  # noqa: E402
import notch_fx  # noqa: E402


def _v(**kw):
    v = R.View(look="strands", scale=1.25, **kw)
    v.w, v.h = R.notch_target(v)
    return v


def test_small_notch_grows_with_size():
    a, b = _v(state="listening", size=1.0), _v(state="listening", size=1.35)
    assert (b.w, b.h) == (R.FX_W * 1.35, R.FX_H * 1.35)
    assert R.render_notch(b).width > R.render_notch(a).width


def test_speaking_notch_unchanged_by_size():
    kw = dict(state="speaking", user_text="내일 일정", reply="내일 오후 3시에 회의가 있어요.")
    a, b = _v(size=1.0, **kw), _v(size=1.6, **kw)
    assert (a.w, a.h) == (b.w, b.h)
    assert R._k(b) == 1.0


def test_strands_spread_when_quiet():
    def height(sp):
        im = notch_fx.draw("strands", "thinking", 0.0, 1.3, 40, spread=sp)
        box = im.getchannel("A").point(lambda a: 255 if a > 60 else 0).getbbox()
        return box[3] - box[1]
    assert height(0.18) > height(0.0) * 1.4


def test_strands_loud_almost_unchanged():
    a = notch_fx.draw("strands", "speaking", 1.0, 1.3, 40, spread=0.0)
    b = notch_fx.draw("strands", "speaking", 1.0, 1.3, 40, spread=0.18)
    assert a.tobytes() == b.tobytes()


def test_alert_notch_unchanged_by_size():
    a = _v(state="alert", user_text="카카오톡", reply="엄마: 저녁 먹었니?", size=1.0)
    b = _v(state="alert", user_text="카카오톡", reply="엄마: 저녁 먹었니?", size=1.6)
    assert (a.w, a.h) == (b.w, b.h) and R._k(b) == 1.0


def test_default_small_notch_size_is_b():
    import json, pathlib
    cfg = json.loads((pathlib.Path(__file__).parent.parent / "config" / "settings.default.json").read_text(encoding="utf-8"))
    assert R.SIZE_DEFAULT == 1.35
    assert cfg["notch_size"] == R.SIZE_DEFAULT


def test_old_saved_size_follows_new_default(tmp_path, monkeypatch):
    import json
    import config
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"notch_size": 1.0}), encoding="utf-8")
    monkeypatch.setattr(config, "settings_path", lambda: f)
    assert config.load_settings()["notch_size"] == R.SIZE_DEFAULT
    f.write_text(json.dumps({"notch_size": 1.6, "notch_size_chosen": True}), encoding="utf-8")
    assert config.load_settings()["notch_size"] == 1.6
