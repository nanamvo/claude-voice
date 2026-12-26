"""부르지 않았는데 대답함 (메모리 남은 문제, .137).

오류 종류: 문장 가운데에 '클로드'가 나오기만 해도 부른 걸로 침 — '나 요즘 클로드 쓰는데 좋더라',
'유튜브에서 클로드 영상 봤어', '너 클로드 알아?', '클로드 같은 AI', '그 클로드라는 거', '구글 클라우드 써'.
이제 호출어 자리와 꼴을 봄: 맨 앞(군말 뒤 포함)·'클로드야'·말 끝에 붙여 부름·시키는 말이면 부른 것,
남 이야기 꼴이면 이야기로 보고 대답하지 않음."""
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

W = ["클로드"]
MENTIONS = ["나 요즘 클로드 쓰는데 좋더라", "유튜브에서 클로드 영상 봤어", "너 클로드 알아?", "클로드 같은 AI",
            "그 클로드라는 거", "구글 클라우드 써", "클라우드에 올렸어", "친구가 클로드 쓴대", "형 클로드 써 봐",
            "어제 유튜브에서 클로드 쓰는 영상 봤는데", "어제 클로드가 그러는데", "이거 클로드한테 물어봐", "클로드는 영어도 잘해"]
CALLS = ["클로드", "클로드 유튜브 꺼", "클로드야 볼륨 줄여", "음 클로드 크롬 열어", "아 클로드 잠깐만", "헤이 클로드",
         "저기 클로드 내일 날씨", "볼륨 줄여 클로드", "유튜브 꺼 줘 클로드야", "오늘 기분 어때 클로드", "클로드 그만",
         "그 클로드 유튜브 꺼", "근데 클로드 이거 뭐야", "클로드 써 봐"]


@pytest.mark.parametrize("s", MENTIONS)
def test_mention_not_a_call(s):
    assert addressed.wake_mention(s, W), s


@pytest.mark.parametrize("s", CALLS)
def test_real_calls_kept(s):
    assert not addressed.wake_mention(s, W), s
    assert addressed.wake_call(s, W) in ("call", ""), s


def test_unknown_when_no_wake():
    assert addressed.wake_call("유튜브 꺼", W) == ""


# ---------------------------------------------------------------- 흐름: 이야기 속 '클로드'에 깨지 않음
from test_flow import make, seg  # noqa: E402


@pytest.mark.parametrize("s", ["나 요즘 클로드 쓰는데 좋더라", "유튜브에서 클로드 영상 봤어", "너 클로드 알아?"])
def test_flow_does_not_wake_on_mention(s):
    a = make()
    a.handle_segment(seg(s))
    assert not a.said, (s, a.said)
    assert not a.brain.calls


def test_flow_wakes_on_call():
    a = make()
    a.handle_segment(seg("클로드 오늘 기분 어때"))
    assert a.said


def test_real_1216_again():
    assert parse("잘못 틀어진 것만 닫아줘").kind == "close_recent"
    i = parse("유튜브 앱 틀어줘")
    assert i.kind == "switch_window" and i.params["name"] == "유튜브"
    assert live_vocab.snap("윤관홍", ["윤가놈"])["name"] == "윤가놈"
