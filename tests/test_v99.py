"""받아쓰기 자신감이 낮은 대상 이름은 실행 전에 되묻기 + 고쳐 준 말 기록 (실제 실패: '윤가놈'→'윤관홍' 으로 엉뚱한 영상)."""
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
import low_conf  # noqa: E402
import stt_deepgram  # noqa: E402
import voice_learn  # noqa: E402
from assistant import Assistant  # noqa: E402
from commands import Intent, parse  # noqa: E402
from config import load_settings  # noqa: E402


def dg(words):
    return {"results": {"channels": [{"alternatives": [{
        "transcript": " ".join(w for w, _ in words),
        "words": [{"word": w, "punctuated_word": w, "confidence": c} for w, c in words]}]}]}}


def W(text, low=(), c_low=0.31, c_hi=0.97):
    return [(w, c_low if w in low else c_hi) for w in text.split()]


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    low_conf._recent.clear()
    low_conf._state = {}
    monkeypatch.setattr(low_conf, "_save", lambda: None)
    yield


# ---------------------------------------------------------------- 응답에서 낱말 자신감 꺼내기
def test_words_of_and_transcript():
    d = dg([("윤관홍", 0.4), ("틀어줘", 0.99)])
    assert low_conf.words_of(d) == [("윤관홍", 0.4), ("틀어줘", 0.99)]
    assert stt_deepgram.transcript_of(d) == "윤관홍 틀어줘"
    assert low_conf.words_of({}) == [] and low_conf.words_of({"results": None}) == []
    assert low_conf.words_of(dg([("a", "x")])) == []     # 숫자 아님 -> 버림


def test_deepgram_keeps_last_words(monkeypatch):
    import json
    st = stt_deepgram.DeepgramSTT(lambda: "k")
    monkeypatch.setattr(st, "_request", lambda *a, **k: (200, json.dumps(dg([("윤관홍", 0.42), ("틀어줘", 0.98)])).encode()))
    assert st.transcribe(b"\x01\x00" * 16000) == "윤관홍 틀어줘"
    assert st.last_words == [("윤관홍", 0.42), ("틀어줘", 0.98)]
    monkeypatch.setattr(st, "_request", lambda *a, **k: (200, b"not json"))
    assert st.transcribe(b"\x01\x00" * 16000) is None and st.last_words == []


# ---------------------------------------------------------------- 언제 되묻나 (종류로)
REAL = [  # 실제로 틀렸던 말 (지훈님 집 PC 기록) + 받아쓰기가 흔들린 낱말
    ("윤관홍 틀어줘", {"윤관홍"}, "윤관홍"),
    ("유튜브에서 윤관홍 틀어 줘", {"윤관홍"}, "윤관홍"),
    ("크롱 창 위로", {"크롱"}, "크롱"),
    ("디스코트 켜 줘", {"디스코트"}, "디스코트"),
    ("메모짱 열어", {"메모짱"}, "메모짱"),
]


@pytest.mark.parametrize("said,low,target", REAL)
def test_low_conf_target_is_asked(said, low, target):
    i = parse(said)
    assert low_conf.TARGET_KEYS.get(i.kind), (said, i)
    got = low_conf.should_ask(i.kind, i.params, W(said, low), names=["크롬", "디스코드", "메모장"])
    assert got and target in got, (said, i, got)


NOT_ASKED = [  # 자신감 높거나, 대상 이름이 없거나, 이미 아는 이름
    ("윤가놈 틀어줘", set()),
    ("크롬 창 위로", {"크롬"}),              # 아는 이름은 낮게 들려도 그대로
    ("클로드 영상 멈춰줘", {"멈춰줘"}),       # 재생 조작: 대상 이름 없음
    ("카톡 커주라 빨리", {"커주라"}),
    ("유튜브 10초 앞으로", {"10초"}),
    ("잘못 틀어진 것만 닫아줘", {"잘못"}),
    ("소리 키워", {"키워"}),
]


@pytest.mark.parametrize("said,low", NOT_ASKED)
def test_not_asked(said, low):
    i = parse(said)
    assert low_conf.should_ask(i.kind, i.params, W(said, low), names=["크롬", "카톡", "유튜브"]) == "", (said, i)


def test_stale_words_never_ask():
    i = parse("디스코트 켜 줘")
    assert low_conf.should_ask(i.kind, i.params, W("전혀 다른 말", {"전혀", "다른", "말"}), names=[]) == ""
    assert low_conf.should_ask(i.kind, i.params, [], names=[]) == ""


def test_confirmed_or_named_not_asked_again():
    p = {"name": "디스코트", "_conf_ok": True}
    assert low_conf.should_ask("open_app", p, W("디스코트 켜", {"디스코트"}), []) == ""
    assert low_conf.should_ask("youtube", {"query": "x", "_named": True}, W("x 틀어", {"x"}), []) == ""


# ---------------------------------------------------------------- 기준은 자동
def test_threshold_follows_recent_and_feedback():
    assert low_conf.threshold() == pytest.approx(low_conf.BASE)
    low_conf.observe([("a", 0.95)] * 40)
    assert low_conf.threshold() == pytest.approx(0.60)
    low_conf._recent.clear()
    low_conf.observe([("a", 0.70)] * 40)                 # 마이크가 나빠 전반적으로 낮으면 덜 물음
    assert low_conf.threshold() == pytest.approx(low_conf.LOW)
    low_conf._recent.clear()
    for _ in range(5):
        low_conf.feedback(True)                            # 물을 때마다 맞았으면 기준을 내림
    assert low_conf.threshold() < low_conf.BASE
    for _ in range(20):
        low_conf.feedback(False)
    assert low_conf.threshold() <= low_conf.HIGH and low_conf._state["adj"] <= 0.15


def test_heard_expires_and_is_taken_once():
    h = low_conf.Heard()
    h.set([("a", 0.3)])
    assert h.take() == [("a", 0.3)] and h.take() == []
    h.set([("a", 0.3)])
    h.at -= 60
    assert h.take() == []


# ---------------------------------------------------------------- 비서 안에서: 되묻고, 고쳐 준 말 기억
def _assistant(monkeypatch):
    voice_learn.forget_all()
    monkeypatch.setattr(assistant_mod, "save_settings", lambda s: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    monkeypatch.setattr(a, "_names_for_snap", lambda: ["크롬", "유튜브"])
    return a


def test_assistant_asks_then_correction_is_remembered(monkeypatch):
    a = _assistant(monkeypatch)
    said = "윤관홍 틀어줘"
    a._hw().set(W(said, {"윤관홍"}))
    i = parse(said)
    assert a._low_conf_ask(i, said) is True
    assert a.pending["type"] == "low_conf" and any("윤관홍" in t and "맞아요" in t for t in a.said)
    ran = []
    a.run_intent = lambda intent, text, fu: ran.append(intent)
    a.handle_text("아니 윤가놈", follow_up=True)
    assert ran and ran[-1].kind == i.kind and ran[-1].params[low_conf.TARGET_KEYS[i.kind]] == "윤가놈"
    assert ran[-1].params.get("_conf_ok")
    assert any(p["wrong"] == "윤관홍" and p["right"] == "윤가놈" for p in voice_learn.load())
    assert low_conf._state.get("wrong") == 1
    voice_learn.forget_all()


def test_assistant_yes_runs_as_is(monkeypatch):
    a = _assistant(monkeypatch)
    said = "디스코트 켜 줘"
    a._hw().set(W(said, {"디스코트"}))
    assert a._low_conf_ask(parse(said), said)
    ran = []
    a.run_intent = lambda intent, text, fu: ran.append(intent)
    a.handle_text("응 맞아", follow_up=True)
    assert ran and ran[-1].params["name"] == "디스코트" and low_conf._state.get("right") == 1


def test_assistant_plain_no_asks_again(monkeypatch):
    a = _assistant(monkeypatch)
    said = "메모짱 열어"
    a._hw().set(W(said, {"메모짱"}))
    assert a._low_conf_ask(parse(said), said)
    ran = []
    a.run_intent = lambda intent, text, fu: ran.append(intent)
    a.handle_text("아니", follow_up=True)
    assert not ran and any("다시 한 번" in t for t in a.said)


def test_assistant_confident_or_typed_runs(monkeypatch):
    a = _assistant(monkeypatch)
    a._hw().set(W("크롬 창 위로"))
    assert a._low_conf_ask(parse("크롬 창 위로"), "크롬 창 위로") is False
    # 손으로 친 말·휴대폰 부탁: 받아쓴 낱말이 없으니 묻지 않음
    assert a._low_conf_ask(parse("디스코트 켜 줘"), "디스코트 켜 줘") is False
    a.settings["low_conf_ask"] = False
    a._hw().set(W("디스코트 켜 줘", {"디스코트"}))
    assert a._low_conf_ask(parse("디스코트 켜 줘"), "디스코트 켜 줘") is False


def test_run_intent_checks_before_acting():
    import inspect
    src = inspect.getsource(Assistant.run_intent)
    assert src.index("_low_conf_ask") < src.index('if k == "youtube"')


@pytest.mark.parametrize("ans", ["아니 됐어", "취소", "그만"])
def test_assistant_cancel(monkeypatch, ans):
    a = _assistant(monkeypatch)
    said = "메모짱 열어"
    a._hw().set(W(said, {"메모짱"}))
    assert a._low_conf_ask(parse(said), said)
    ran = []
    a.run_intent = lambda intent, text, fu: ran.append(intent)
    a.handle_text(ans, follow_up=True)
    assert not ran and a.said[-1] == "알겠어요."


# ---------------------------------------------------------------- 말하는 도중: 맞장구는 계속, 고쳐 말하면 멈춤
# (구글 'Gemini Live Duplex 1' 릴스의 아이디어: '응'에는 안 멈추고 진짜 끼어들기에만 멈춤 — 우리 PC 안에서만)
def _talking(monkeypatch):
    a = _assistant(monkeypatch)
    a.stopped = []
    monkeypatch.setattr(a, "_barge", lambda text, end: a.stopped.append(end))
    a._headset = lambda: True
    a.speaker.current = "오늘 서울은 맑고 낮 기온은 12도예요."
    return a


@pytest.mark.parametrize("heard", ["응", "응 응", "어어", "그렇구나", "아하", "오 대박", "맞아 맞아", "음 그래"])
def test_backchannel_keeps_talking(monkeypatch, heard):
    a = _talking(monkeypatch)
    a._on_barge(heard, 3.0)
    assert a.stopped == []


@pytest.mark.parametrize("heard", ["아니", "아니 그게 아니라", "응 근데 그거 말고", "아니야 잠깐 엣지로", "그거 아니고 엑셀",
                                   "어 아니 다른 거", "잘못 들었어"])
def test_redirect_stops_and_listens(monkeypatch, heard):
    a = _talking(monkeypatch)
    a._on_barge(heard, 3.0)
    assert a.stopped and a.stopped[0] in (False, True), heard
    if "잠깐" not in heard:
        assert a.stopped == [False]                 # 끝내지 않고 듣기


def test_redirect_needs_loud_voice_and_not_own_words(monkeypatch):
    a = _talking(monkeypatch)
    a._on_barge("아니 그게 아니라", 1.2)              # 스피커 소리 크기
    assert a.stopped == []
    a.speaker.current = "아니요, 그게 아니라 내일이에요."
    a._on_barge("그게 아니라", 3.0)                   # 비서가 읽는 문장 속 말
    assert a.stopped == []
    a.speaker.current = "오늘 맑아요."
    a._headset = lambda: False
    a._aec_on = lambda: False
    a._on_barge("아니 그게 아니라", 3.0)              # 스피커로 들을 땐 '클로드'로만
    assert a.stopped == []


def test_bare_redirect_tail_is_not_a_command(monkeypatch):
    a = _assistant(monkeypatch)
    a._barge_at = time.time()
    assert a._barge_leftover("아니") and a._barge_leftover("그거 말고")
    assert not a._barge_leftover("아니 엣지로 열어")
