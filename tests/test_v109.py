"""되묻기 대답 (빠르게·웅얼거린 '응/어/아니 ○○', 대답 대신 새 명령), 한 번 확인한 이름은 다시 안 묻기,
사람끼리 대화 모드에서도 방금 부른 차례의 '아니 그거 말고 ○○'는 받기."""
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

import addressed  # noqa: E402
import assistant as assistant_mod  # noqa: E402
import confirm_reply  # noqa: E402
import live_vocab  # noqa: E402
import low_conf  # noqa: E402
import voice_learn  # noqa: E402
from assistant import Assistant  # noqa: E402
from commands import parse  # noqa: E402
from config import load_settings  # noqa: E402


def K(t):
    return parse(t).kind


def W(text, low=(), c_low=0.31, c_hi=0.97):
    return [(w, c_low if w in low else c_hi) for w in text.split()]


@pytest.fixture(autouse=True)
def _reset(monkeypatch, tmp_path):
    monkeypatch.setattr(live_vocab, "_file", lambda: tmp_path / "names.json")
    low_conf._recent.clear()
    low_conf._state = {}
    monkeypatch.setattr(low_conf, "_save", lambda: None)
    yield


# ---------------------------------------------------------------- 대답 가르기 (종류로)
@pytest.mark.parametrize("said", ["응", "으응", "어어", "네에", "넹", "웅", "엉", "ㅇㅇ", "응응응", "맞아", "맞어", "맞아요",
                                  "응 맞아", "어 그래", "그래 해줘", "어 그거 틀어줘", "네 맞습니다", "그치", "응 그거로", "어. 맞아."])
def test_yes_even_fast_or_mumbled(said):
    assert confirm_reply.classify(said, K)[0] == "yes", said


@pytest.mark.parametrize("said", ["아니", "아니야", "아뇨", "아냐", "아니요.", "아니 아니"])
def test_plain_no(said):
    assert confirm_reply.classify(said, K) == ("no", ""), said


@pytest.mark.parametrize("said,name", [("아니 윤가놈", "윤가놈"), ("아니 윤가놈이라고", "윤가놈"), ("그거 말고 유희왕", "유희왕"),
                                       ("아니 그거 말고 유희왕", "유희왕"), ("아니야 디스코드", "디스코드"), ("그게 아니라 메모장", "메모장"),
                                       ("아니 님도하셈 말이야", "님도하셈")])
def test_fix(said, name):
    assert confirm_reply.classify(said, K) == ("fix", name), said


@pytest.mark.parametrize("said", ["됐어", "취소", "그만", "아니 됐어", "괜찮아"])
def test_cancel(said):
    assert confirm_reply.classify(said, K)[0] == "cancel", said


@pytest.mark.parametrize("said,rest", [("어 볼륨 줄여", "볼륨 줄여"), ("응 근데 오늘 날씨 어때", "근데 오늘 날씨 어때"),
                                       ("아니 볼륨 줄여", "볼륨 줄여")])
def test_new_command_instead_of_answer(said, rest):
    assert confirm_reply.classify(said, K) == ("new", rest), said


@pytest.mark.parametrize("said", ["볼륨 줄여", "어디 있어", "반응 속도 어때", "오늘 날씨", "어제 본 거"])
def test_not_an_answer(said):
    assert confirm_reply.classify(said, K) == ("", ""), said     # 기다림 풀고 보통 말로


# ---------------------------------------------------------------- 비서에서
def _assistant(monkeypatch):
    voice_learn.forget_all()
    monkeypatch.setattr(assistant_mod, "save_settings", lambda s: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    monkeypatch.setattr(a, "_names_for_snap", lambda: ["크롬", "유튜브"] + list(live_vocab.taught()))
    a.ran = []
    a.run_intent = lambda intent, text, fu: a.ran.append(intent)
    return a


def _ask(a, said, low):
    a._hw().set(W(said, low))
    assert a._low_conf_ask(parse(said), said) is True
    assert a.pending and a.pending["type"] == "low_conf"


@pytest.mark.parametrize("ans", ["어어", "으응", "넹", "응 맞아", "그래 해줘"])
def test_mumbled_yes_runs(monkeypatch, ans):
    a = _assistant(monkeypatch)
    _ask(a, "디스코트 켜 줘", {"디스코트"})
    a.handle_text(ans, follow_up=True)
    assert a.ran and a.ran[-1].params["name"] == "디스코트" and a.pending is None


def test_other_command_is_not_eaten(monkeypatch):
    a = _assistant(monkeypatch)
    _ask(a, "디스코트 켜 줘", {"디스코트"})
    a.handle_text("어 볼륨 줄여", follow_up=True)
    assert a.ran and a.ran[-1].kind == parse("볼륨 줄여").kind != "open_app"
    assert all(i.params.get("name") != "디스코트" for i in a.ran)
    assert a.pending is None


def test_same_kind_correction_with_verb(monkeypatch):
    a = _assistant(monkeypatch)
    said = "윤관홍 틀어줘"
    _ask(a, said, {"윤관홍"})
    key = low_conf.TARGET_KEYS[parse(said).kind]
    a.handle_text("아니 그거 말고 윤가놈", follow_up=True)
    assert a.ran[-1].params[key] == "윤가놈"
    a.ran.clear()
    _ask(a, said, {"윤관홍"})
    a.handle_text("아니 윤가놈 틀어줘", follow_up=True)
    assert a.ran and a.ran[-1].params[key] == "윤가놈"
    voice_learn.forget_all()


def test_confirmed_name_not_asked_again(monkeypatch):
    a = _assistant(monkeypatch)
    said = "젤다왕눈 켜 줘"
    _ask(a, said, {"젤다왕눈"})
    a.handle_text("응", follow_up=True)
    assert a.ran
    a._hw().set(W(said, {"젤다왕눈"}))
    assert a._low_conf_ask(parse(said), said) is False      # 한 번 맞다고 했으니 바로 실행


def test_name_confirm_new_command_not_eaten(monkeypatch):
    a = _assistant(monkeypatch)
    i = parse("윤관홍 틀어줘")
    a.pending = {"type": "name_confirm", "name": "윤가놈", "heard": "윤관홍", "text": "윤관홍 틀어줘",
                 "intent": i, "orig": i}
    a.handle_text("어 볼륨 줄여", follow_up=True)
    assert a.ran and a.ran[-1].kind == parse("볼륨 줄여").kind and a.pending is None


def test_name_confirm_fast_yes(monkeypatch):
    a = _assistant(monkeypatch)
    i = parse("윤관홍 틀어줘")
    a.pending = {"type": "name_confirm", "name": "윤가놈", "heard": "윤관홍", "text": "윤관홍 틀어줘",
                 "intent": i, "orig": i}
    a.handle_text("으응", follow_up=True)
    assert a.ran and a.ran[-1] is i
    voice_learn.forget_all()


def test_old_substring_bugs_gone():
    # 예전엔 '그거 말고 ○○'가 '그거'로 시작해 '맞아'로, '어디 ...'가 '어'로 시작해 '응'으로 잘못 갔음
    assert confirm_reply.classify("그거 말고 유희왕", K)[0] == "fix"
    assert confirm_reply.classify("어디 있어", K)[0] == ""


# ---------------------------------------------------------------- 사람끼리 대화 모드 + '아니 그거 말고'
def test_looks_correction():
    for t in ["아니 그거 말고 유희왕", "그거 말고 유희왕", "아니 유희왕 틀어줘", "그게 아니라 엑셀"]:
        assert addressed.looks_correction(t), t
    for t in ["아니", "그거 좋다", "유희왕 재밌지", "아 진짜?"]:
        assert not addressed.looks_correction(t), t


def test_gate_correction_after_call_in_chatter():
    g = addressed.Gate(None)
    now = time.time()
    g.chatter_until = now + 60
    assert g.decide("아니 그거 말고 유희왕", 2.0, False, False, False, now=now)[0] is False   # 안 불렀으면 친구 말
    g.called(now - 5)
    assert g.decide("아니 그거 말고 유희왕", 2.0, False, False, False, now=now)[0] is True
    assert g.decide("유희왕 재밌지", 2.0, False, False, False, now=now)[0] is False            # 고쳐 말한 게 아니면 그대로
    assert g.decide("아니 그거 말고 유희왕", 30.0, False, False, False, now=now)[0] is False   # 한참 뒤면 아님
    g.called(now - 60)
    assert g.decide("아니 그거 말고 유희왕", 2.0, False, False, False, now=now)[0] is False


def _talking(monkeypatch):
    a = _assistant(monkeypatch)
    a._addr_gate = addressed.Gate(None)
    a.stopped = []
    monkeypatch.setattr(a, "_barge", lambda text, end: a.stopped.append(end))
    a._headset = lambda: True
    a.speaker.current = "유튜브에서 북어국 영상을 틀어 드릴게요."
    return a


def test_barge_in_chatter_only_after_direct_call(monkeypatch):
    a = _talking(monkeypatch)
    a._gate().chatter_until = time.time() + 60
    a._on_barge("아니 그거 말고 님도하셈", 3.0)
    assert a.stopped == []                       # 친구의 '아니'일 수 있음
    a._gate().called()
    a._on_barge("아니 그거 말고 님도하셈", 3.0)
    assert a.stopped == [False]                  # 방금 '클로드'라고 부른 차례면 멈추고 들음


def test_backchannel_still_ignored_after_call(monkeypatch):
    a = _talking(monkeypatch)
    a._gate().chatter_until = time.time() + 60
    a._gate().called()
    for h in ["응", "어어", "그렇구나"]:
        a._on_barge(h, 3.0)
    assert a.stopped == []


def test_wake_paths_mark_called():
    import inspect
    src = inspect.getsource(Assistant.handle_segment)
    assert src.count(".called()") >= 3
