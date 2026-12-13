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
