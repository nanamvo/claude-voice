"""'클로드'와 소리가 비슷한 다른 낱말에 깨지 않기 (.139, 부르지 않았는데 대답함 이어서).

오류 종류: 느슨한 호출어 귀가 '클로버 먹을래', '블로그 봐', '클래스 몇 시야', '크로스 핏 가자', '클로이가 왔어'를
'클로드'로 잡고, 대답 직후 이어 듣는 중엔 정확한 받아쓰기에서도 그대로 부른 걸로 쳤음. 빠른 명령 길은
정확한 받아쓰기 확인 없이 바로 할 수 있었음. 이제 비슷한 소리 낱말만 있고 진짜 호출어가 없으면 부른 게 아님.
(LiveKit WakeWord 2 의 hard-negative 생각, Apache-2.0 — 모델·코드는 안 씀)"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import addressed  # noqa: E402
import live_vocab  # noqa: E402
from commands import parse  # noqa: E402
from text_utils import find_wake  # noqa: E402

W = ["클로드"]
NEAR = ["클로버 먹을래", "클로이가 왔어", "블로그 봐", "클래스 몇 시야", "크로스 핏 가자", "구글 클라우드", "클라우드에 올렸어"]


@pytest.mark.parametrize("s", NEAR)
def test_near_words_are_not_calls(s):
    assert addressed.hard_negative(s, W), s


@pytest.mark.parametrize("s", ["클로드", "클로드 블로그 열어", "클로드야 클래스 몇 시야", "클로드 클라우드 열어", "유튜브 꺼"])
def test_real_calls_not_blocked(s):
    assert not addressed.hard_negative(s, W), s


def test_loose_ear_still_hears_them_so_the_guard_matters():
    assert any(find_wake(s, W, 0.7) for s in NEAR[:5])


from test_flow import make, seg  # noqa: E402


def test_follow_up_near_word_not_a_call(monkeypatch):
    a = make()
    monkeypatch.setattr(a, "_transcribe", lambda s: "클로버 먹을래")
    assert not (find_wake("클로버 먹을래", W, 0.7) and not addressed.hard_negative("클로버 먹을래", W))


def test_flow_near_word_asleep_no_answer():
    a = make()
    a.handle_segment(seg("블로그 봐"))
    a.handle_segment(seg("클래스 몇 시야"))
    assert not a.said and not a.brain.calls


def test_flow_real_call_answers():
    a = make()
    a.handle_segment(seg("클로드 오늘 기분 어때"))
    assert a.said


def test_real_1216_again():
    assert parse("잘못 틀어진 것만 닫아줘").kind == "close_recent"
    i = parse("유튜브 앱 틀어줘")
    assert i.kind == "switch_window" and i.params["name"] == "유튜브"
    assert live_vocab.snap("윤관홍", ["윤가놈"])["name"] == "윤가놈"
