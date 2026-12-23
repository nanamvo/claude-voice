"""대답 직후 이어 듣기: 이어지는 말('그럼 내일은?', '그리고 크롬도', '그거 다시')은 받고,
옆 사람에게 한 말('밥 먹었어?', '걔가 뭐래', '야 이거 봐봐', '진짜 웃기다')은 받지 않음.
말하다 끊긴 조각('유튜브 그…', '크롬 좀…')은 잠깐 들고 있다가 이어 말한 것과 합침."""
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
import audio  # noqa: E402
from assistant import Assistant  # noqa: E402
from commands import parse  # noqa: E402
from config import load_settings  # noqa: E402


def _decide(text, since=3.0, asked=False):
    g = addressed.Gate(None)
    return g.decide(text, since, asked, False, parse(text).kind != "chat")[0]


@pytest.mark.parametrize("said", ["그럼 내일은", "그럼 모레는", "그리고 크롬도", "또", "그거 다시", "내일은?", "부산은",
                                  "그럼 다음 거", "그리고 메모도 해줘", "더 크게", "방금 잘못 들었어", "오늘 뭐 했어"])
def test_follow_ups_are_mine(said):
    assert _decide(said), said


@pytest.mark.parametrize("said", ["밥 먹었어?", "그래서 걔가 뭐래", "야 이거 봐봐", "아 진짜 웃기다", "너 어디야", "쟤는 왜 저래",
                                  "ㅋㅋ 대박", "같이 갈래?"])
def test_side_talk_dropped(said):
    assert not _decide(said), said


def test_side_talk_words_with_a_command_still_run():
    for s in ["대박 영상 틀어줘", "그럼 웃긴 영상 틀어줘", "유튜브 봐봐"]:
        assert _decide(s), s


def test_answer_to_my_question_kept_even_if_it_looks_like_side_talk():
    assert _decide("밥 먹었어", asked=True)


def test_side_talk_after_a_long_while_still_dropped_and_old_rule_kept():
    assert not _decide("그럼 내일은", since=30.0)


# ---------------------------------------------------------------- 끊긴 조각 합치기
@pytest.mark.parametrize("frag", ["유튜브 그", "크롬 좀", "유튜브에서", "그거", "볼륨 좀", "유튜브 어"])
def test_dangling(frag):
    assert audio.dangling(frag), frag


@pytest.mark.parametrize("whole", ["10초 앞으로", "크롬 창 위로", "유튜브", "다음", "방금 잘못 들었어", "볼륨 줄여", "좋아",
                                   "유튜브 앱으로"])
def test_not_dangling(whole):
    assert not audio.dangling(whole), whole


def _assistant(monkeypatch):
    monkeypatch.setattr(assistant_mod, "save_settings", lambda s: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.texts = []
    a.handle_text = lambda text, follow_up: a.texts.append((text, follow_up))
    a.ui.show = lambda *x, **k: None
    a.FRAG_HOLD = 0.3
    return a


def test_fragment_joined_with_next_words(monkeypatch):
    a = _assistant(monkeypatch)
    a._hand_off("유튜브 그", False)
    assert a.texts == []                         # 들고 기다림
    a._hand_off("노래 틀어줘", True)
    assert a.texts == [("유튜브 그 노래 틀어줘", False)]
    time.sleep(0.4)
    assert len(a.texts) == 1                     # 시간이 지나도 두 번 처리 안 함


def test_fragment_alone_runs_after_wait(monkeypatch):
    a = _assistant(monkeypatch)
    a._hand_off("크롬 좀", True)
    time.sleep(0.5)
    assert a.texts == [("크롬 좀", True)]


def test_whole_sentence_goes_at_once(monkeypatch):
    a = _assistant(monkeypatch)
    a._hand_off("유튜브 꺼줘", True)
    assert a.texts == [("유튜브 꺼줘", True)]


def test_stop_drops_held_fragment(monkeypatch):
    a = _assistant(monkeypatch)
    a._hand_off("유튜브 그", True)
    a.stop_everything("테스트")
    time.sleep(0.5)
    assert a.texts == []


def test_pending_question_answers_not_held(monkeypatch):
    a = _assistant(monkeypatch)
    a.pending = {"type": "low_conf"}
    a._hand_off("그거", True)
    assert a.texts == [("그거", True)]
