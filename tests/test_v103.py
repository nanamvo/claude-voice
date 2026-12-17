"""v.103: 친구와 대화할 때 아무 말에나 반응하지 않기 (지훈 2026-12-17 실제 불만에서 나온 시험).

'아까 친구랑 대화하는데 비서가 너무 마구잡이로 반응하더라' -> 예시 하나가 아니라 같은 종류 전부:
이어듣기 중 남과 한 말, '클로드가~' 같은 이야기, 웃음·맞장구, 친구의 '아니'에 말 끊기.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import addressed  # noqa: E402
import assistant as assistant_mod  # noqa: E402
from assistant import Assistant  # noqa: E402
from audio import Segment  # noqa: E402
from config import load_settings  # noqa: E402

import pytest  # noqa: E402

# 친구와 나누는 말 (비서한테 한 말 아님)
CHATTER = [
    "아니 그게 아니라 걔가 어제 그랬다니까",
    "ㅋㅋ 진짜?",
    "밥 먹었어?",
    "유튜브 그거 봤어?",
    "근데 너 내일 시간 돼?",
    "헐 대박",
    "나도 그거 사려고 했는데 너무 비싸더라",
    "아 그 사람 원래 그래",
    "롤 한 판 더 할래 말래",
]
# 비서한테 한 이어지는 말 (계속 들어야 함)
FOR_ME_ANYTIME = ["볼륨 줄여", "그거 꺼줘", "유튜브 일시정지 해줘", "다음 영상 틀어 줄래"]
FOR_ME_RIGHT_AFTER = ["그럼 내일은?", "그거 누가 만들었어?", "더 자세히 알려줘", "왜?"]


def _a(monkeypatch, tmp_path=None):
    monkeypatch.setattr(assistant_mod, "save_settings", lambda s: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a._addr_gate = addressed.Gate(None)
    a.said, a.texts, a.fast = [], [], []
    a.speaker.say = lambda t: a.said.append(t)
    a.speaker.say_async = lambda t: a.said.append(t)
    a.ui.show = lambda state, **k: None
    a.ui.hide = lambda: None
    a.handle_text = lambda text, follow_up: a.texts.append((text, follow_up))
    a._run_fast = lambda intent, text: a.fast.append((intent.kind, text))
    return a


def _seg(text, conf=1.0):
    now = time.time()
    return Segment(text, b"\0\0" * 1600, now - 1, now, now, conf=conf)


def _awake(a, since_reply, last_reply="네, 알겠어요."):
    a.awake_until = time.time() + 25
    a.speaker.last_spoke_end = time.time() - since_reply
    a._turn_done_at = 0.0
    a._last_reply = last_reply


# ------------------------------------------------------------------ 친구와 하는 말은 조용히
@pytest.mark.parametrize("text", CHATTER)
def test_chatter_after_a_while_is_silent(monkeypatch, text):
    a = _a(monkeypatch)
    _awake(a, since_reply=12)
    a.handle_segment(_seg(text))
    assert not a.texts and not a.fast and not a.said, text


@pytest.mark.parametrize("text", ["ㅋㅋㅋ", "헐 대박", "아 진짜?", "그렇구나", "와 미쳤다"])
def test_reactions_right_after_reply_are_silent(monkeypatch, text):
    a = _a(monkeypatch)
    _awake(a, since_reply=1.5, last_reply="내일은 맑고 영하 3도예요.")
    a.handle_segment(_seg(text))
    assert not a.texts and not a.said, text


def test_two_side_talks_close_follow_up_until_called(monkeypatch):
    a = _a(monkeypatch)
    _awake(a, since_reply=12)
    a.handle_segment(_seg("밥 먹었어?"))
    assert a.awake
    a.handle_segment(_seg("아 그 사람 원래 그래"))
    assert not a.awake and a._gate().chatter()
    # 사람끼리 이야기하는 동안 비서가 말하고 있어도 친구의 '아니'에 멈추지 않음
    assert a._redirect_in(["아니", "그게", "아니라"], "") and a._gate().chatter()


def test_friend_no_does_not_cut_speech_while_people_talk(monkeypatch):
    a = _a(monkeypatch)
    cut = []
    a._barge = lambda text, end: cut.append((text, end))
    a._headset = lambda: True
    a.speaker.current = "내일은 맑고 영하 3도예요."
    a._on_barge("아니 그게 아니라", 3.0)
    assert cut == [("아니 그게 아니라", False)]          # 평소엔 고쳐 말하기로 멈춤 (.101)
    cut.clear()
    a._gate().chatter_until = time.time() + 60
    a._on_barge("아니 그게 아니라", 3.0)
    assert cut == []                                     # 사람끼리 이야기 중엔 안 멈춤
    a._on_barge("그만", 3.0)
    assert cut == [("그만", True)]                       # '그만'은 그대로 멈춤


# ------------------------------------------------------------------ 나한테 한 말은 그대로
@pytest.mark.parametrize("text", FOR_ME_ANYTIME)
def test_clear_requests_still_work_without_wake(monkeypatch, text):
    a = _a(monkeypatch)
    _awake(a, since_reply=15)
    a.handle_segment(_seg(text))
    assert a.texts or a.fast, text


@pytest.mark.parametrize("text", FOR_ME_RIGHT_AFTER)
def test_follow_up_questions_right_after_reply(monkeypatch, text):
    a = _a(monkeypatch)
    _awake(a, since_reply=2, last_reply="오늘은 맑아요.")
    a.handle_segment(_seg(text))
    assert a.texts and a.texts[0][1] is True, text


def test_yes_answers_my_question(monkeypatch):
    a = _a(monkeypatch)
    _awake(a, since_reply=2, last_reply="다음 영상도 틀어 드릴까요?")
    a.handle_segment(_seg("응"))
    assert a.texts == [("응", True)]


def test_wake_word_always_works_even_while_people_talk(monkeypatch):
    a = _a(monkeypatch)
    _awake(a, since_reply=12)
    a._gate().chatter_until = time.time() + 60
    a.handle_segment(_seg("클로드 오늘 기분 어때"))
    assert a.texts == [("오늘 기분 어때", False)]
    a.handle_segment(_seg("클로드 지금 몇 시야"))
    assert a.fast and a.fast[-1][0] == "time"


def test_pending_question_answer_is_always_taken(monkeypatch):
    a = _a(monkeypatch)
    _awake(a, since_reply=20)
    a.pending = {"type": "low_conf"}
    a.handle_segment(_seg("아니 윤가놈"))
    assert a.texts


# ------------------------------------------------------------------ '클로드' 이야기 vs 부르기
@pytest.mark.parametrize("text", ["클로드가 그러는데 내일 비 온대", "클로드한테 물어봐", "클로드는 이런 거 못 해",
                                  "클로드도 그거 알아", "클로드랑 얘기했는데"])
def test_talking_about_claude_is_not_calling(text):
    assert addressed.wake_mention(text, ["클로드"]), text


@pytest.mark.parametrize("text", ["클로드 볼륨 줄여", "클로드야 몇 시야", "야 클로드 유튜브 켜줘", "클로드", "클로드 클로드가 뭐야"])
def test_calling_claude_is_calling(text):
    assert not addressed.wake_mention(text, ["클로드"]), text


def test_mention_does_not_wake(monkeypatch):
    a = _a(monkeypatch)
    a.awake_until = 0
    a.handle_segment(_seg("클로드가 그러는데 내일 비 온대"))
    assert not a.awake and not a.texts and not a.said


# ------------------------------------------------------------------ 기준은 자동
def test_window_widens_when_dropped_line_is_repeated_with_wake(tmp_path):
    g = addressed.Gate(tmp_path / "addressed.json")
    w0 = g.window
    ok, _ = g.decide("오늘 저녁 메뉴 추천", since_reply=w0 + 2, asked=False, pending=False, command=False)
    assert not ok
    g.note_other("오늘 저녁 메뉴 추천")
    assert g.woke_with("오늘 저녁 메뉴 추천해 줘")
    assert g.window == w0 + 1 and addressed.Gate(tmp_path / "addressed.json").window == w0 + 1
    assert not g.woke_with("전혀 다른 말")


def test_window_narrows_when_people_talk_and_stays_in_range(tmp_path):
    g = addressed.Gate(tmp_path / "a.json")
    w0 = g.window
    now = time.time()
    g.note_other("밥 먹었어?", now)
    assert g.note_other("응 아까", now + 3)
    assert g.window < w0 and g.chatter(now + 10)
    for i in range(100):
        g.chatter_until = 0
        g._others = []
        g.note_other("a", now + 100 + i * 100)
        g.note_other("b", now + 101 + i * 100)
    assert g.window >= addressed.WIN_MIN
    for _ in range(50):
        g._dropped = [(time.time(), "x 켜")]
        g.woke_with("x 켜")
    assert g.window <= addressed.WIN_MAX


def test_real_exchange_resets_side_talk_count():
    g = addressed.Gate(None)
    now = time.time()
    g.note_other("밥 먹었어?", now)
    g.addressed_now(now + 1)
    assert not g.note_other("응 먹었어", now + 2) and not g.chatter(now + 3)


def test_ambient_talk_while_asleep_turns_on_people_talking():
    g = addressed.Gate(None)
    now = time.time()
    for i in range(3):
        g.note_ambient(now + i)
    assert g.chatter(now + 5)


def test_asked_question_and_request_shapes():
    assert addressed.asked_question("다음 영상도 틀어 드릴까요?")
    assert addressed.asked_question("윤가놈 맞아요?")
    assert not addressed.asked_question("네, 껐어요.")
    assert addressed.looks_request("볼륨 좀 줄여") and addressed.looks_request("그거 꺼줘 빨리")
    assert not addressed.looks_request("유튜브 그거 봤어?") and not addressed.looks_request("밥 먹었어")


def test_ai_rule_prefers_ignore_for_other_topics():
    import brain
    assert "애매하면 @ignore" in brain.STREAM_RULES
