"""방금 한 일에 이어 짧게 한 말('반대로', '두 번 더', '10초 더', '더 앞으로', '너무 작아', '아까처럼'),
받아쓰기가 이름 가운데를 띄어 쓴 경우('윤가 놈', '더지 랜드', '님도 하셈')."""
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import assistant as assistant_mod  # noqa: E402
import followup  # noqa: E402
import live_vocab  # noqa: E402
from assistant import Assistant  # noqa: E402
from commands import parse  # noqa: E402
from config import load_settings  # noqa: E402


def L(kind, params, age=5):
    return (kind, params, "", time.time() - age)


VOL_DOWN = ("volume", {"dir": "down", "amount": 10})
SEEK_FWD = ("yt_key", {"keys": ["l"], "times": 1, "say": "10초 앞으로 갔어요."})
NEXT = ("media", {"cmd": "next"})


@pytest.mark.parametrize("said,last,kind,check", [
    ("반대로", VOL_DOWN, "volume", lambda p: p["dir"] == "up"),
    ("아니 반대로", SEEK_FWD, "yt_key", lambda p: p["keys"] == ["j"] and "뒤로" in p["say"]),
    ("거꾸로", NEXT, "media", lambda p: p["cmd"] == "prev"),
    ("다시", VOL_DOWN, "volume", lambda p: p["dir"] == "down"),
    ("아까처럼", SEEK_FWD, "yt_key", lambda p: p["keys"] == ["l"]),
    ("더 앞으로", SEEK_FWD, "yt_key", lambda p: p["keys"] == ["l"]),
    ("조금 더 뒤로", SEEK_FWD, "yt_key", lambda p: p["keys"] == ["j"]),
    ("30초 더", SEEK_FWD, "yt_key", lambda p: p["times"] == 3 and p["say"].startswith("30초 앞으로")),
    ("너무 작아", VOL_DOWN, "volume", lambda p: p["dir"] == "up"),
    ("하나 더", NEXT, "media", lambda p: p["cmd"] == "next"),
])
def test_followup(said, last, kind, check):
    out = followup.resolve(said, L(*last))
    assert len(out) == 1 and out[0].kind == kind and check(out[0].params), (said, out)


def test_times_more():
    assert len(followup.resolve("두 번 더", L(*VOL_DOWN))) == 2
    assert len(followup.resolve("세 번 더", L(*NEXT))) == 3
    assert len(followup.resolve("5번 더", L(*NEXT))) == 5


def test_followup_needs_recent_and_fitting_action():
    assert followup.resolve("반대로", L(*VOL_DOWN, age=600)) == []          # 한참 지나면 모름
    assert followup.resolve("반대로", L("open_app", {"name": "크롬"})) == []  # 뒤집을 수 없는 일
    assert followup.resolve("더 앞으로", L(*VOL_DOWN)) == []                # 영상 넘기기 뒤에만
    assert followup.resolve("반대로", None) == []
    for s in ["그래", "응", "오늘 날씨 어때", "다시 말해 줘", "반대 의견은?"]:
        assert followup.resolve(s, L(*VOL_DOWN)) == [], s


def test_old_misparses():
    # 예전엔 '더 앞으로'가 '더'라는 창을 찾았고, '반대로'·'두 번 더'·'10초 더'는 못 알아들었음
    assert parse("더 앞으로").kind == "switch_window" and parse("더 앞으로").params["name"] == "더"
    for s in ["반대로", "두 번 더", "10초 더"]:
        assert parse(s).kind == "chat"


def _assistant(monkeypatch):
    monkeypatch.setattr(assistant_mod, "save_settings", lambda s: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    s["intent_ai"] = False
    a = Assistant(settings=s, start_audio=False)
    a.speaker.say = lambda t: None
    a.ran = []
    a.run_intent = lambda intent, text, fu: a.ran.append(intent)
    return a


def test_dispatch_uses_last_action(monkeypatch):
    a = _assistant(monkeypatch)
    a._last_action = ("volume", {"dir": "down", "amount": 10}, "볼륨 줄여", time.time())
    a._dispatch("반대로", parse("반대로"), True)
    assert a.ran and a.ran[-1].kind == "volume" and a.ran[-1].params["dir"] == "up"
    a.ran.clear()
    a._last_action = ("yt_key", {"keys": ["l"], "times": 1, "say": "10초 앞으로 갔어요."}, "", time.time())
    a._dispatch("더 앞으로", parse("더 앞으로"), True)
    assert a.ran and a.ran[-1].kind == "yt_key"


# ---------------------------------------------------------------- 이름 가운데 띄어 쓴 받아쓰기
NAMES = ["윤가놈", "님도하셈", "유희왕", "더지랜드", "디스코드"]


@pytest.mark.parametrize("heard,text,name", [
    ("윤가 놈", "윤가놈", "윤가놈"), ("님도 하셈 틀어줘", "님도하셈 틀어줘", "님도하셈"),
    ("더지 랜드 켜", "더지랜드 켜", "더지랜드"), ("더지 랜드를 켜", "더지랜드를 켜", "더지랜드"),
    ("윤 가 놈 영상", "윤가놈 영상", "윤가놈")])
def test_split_name_joined(heard, text, name):
    r = live_vocab.snap(heard, NAMES)
    assert r and r["text"] == text and r["name"] == name and r["sure"], (heard, r)


@pytest.mark.parametrize("heard", ["윤가놈 틀어줘", "유희왕", "더지랜드 켜"])
def test_correct_name_untouched(heard):
    assert live_vocab.snap(heard, NAMES) is None


def test_old_sound_alikes_still_snap():
    for h, n in [("윤관홍", "윤가놈"), ("윤간놈", "윤가놈"), ("유이왕", "유희왕"), ("디스코트", "디스코드"), ("님두하셈", "님도하셈")]:
        r = live_vocab.snap(h, NAMES)
        assert r and r["name"] == n, (h, r)
