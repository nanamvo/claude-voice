"""빠르게 말할 때 앞에 붙는 군더더기('음 그러니까', '그 뭐냐', '아 맞다', '있잖아')가 이름에 섞이지 않게,
지난 회차 종류(문장 끝 호출어, 되묻기 대답, 창 지칭)의 변형까지."""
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

import confirm_reply  # noqa: E402
import refers  # noqa: E402
from commands import parse, strip_disfluency  # noqa: E402
from text_utils import find_wake  # noqa: E402

# 예전엔 군더더기가 이름이 됐음: '그러니까 유튜브', '뭐냐 크롬', '맞다 유튜브', '있잖아 멈춰'
FILLER_CASES = [
    ("음 그러니까 유튜브 꺼줘", "close_app", "name", "유튜브"),
    ("아 그 뭐냐 크롬 켜", "open_app", "name", "크롬"),
    ("뭐지 그 메모장 열어줘", "open_app", "name", "메모장"),
    ("아 맞다 유튜브 꺼줘", "close_app", "name", "유튜브"),
    ("암튼 유튜브 꺼", "close_app", "name", "유튜브"),
    ("어 그럼 크롬 켜", "open_app", "name", "크롬"),
    ("일단 메모장 켜", "open_app", "name", "메모장"),
    ("그니까 디스코드 켜줘", "open_app", "name", "디스코드"),
    ("그 뭐더라 메모장 켜", "open_app", "name", "메모장"),
    ("어쨌든 크롬 꺼", "close_app", "name", "크롬"),
]


@pytest.mark.parametrize("said,kind,key,val", FILLER_CASES)
def test_filler_not_in_name(said, kind, key, val):
    i = parse(said)
    assert i.kind == kind and i.params.get(key) == val, (said, i)


@pytest.mark.parametrize("said,kind", [("그 있잖아 유튜브 멈춰", "media"), ("음... 다음 거", "media"),
                                       ("근데 소리 줄여", "volume"), ("어 저기 볼륨 좀 줄여줄래", "volume")])
def test_filler_before_other_commands(said, kind):
    assert parse(said).kind == kind, (said, parse(said))


@pytest.mark.parametrize("said", ["음", "어어", "그러니까", "근데", "있잖아"])
def test_filler_alone_stays(said):
    assert strip_disfluency(said) == said


@pytest.mark.parametrize("said", ["그 창 위로", "그 앱 닫아", "저 창 닫아", "그 영상 꺼", "그거 꺼", "아니 그거 말고 유희왕",
                                  "그게 아니라 엑셀"])
def test_demonstratives_and_corrections_kept(said):
    out = strip_disfluency(said)
    assert out.split()[0] == said.split()[0], (said, out)    # '그 창'의 '그', '아니' 는 군더더기가 아님


def test_filler_plus_trailing_name():
    w = find_wake("음 그러니까 볼륨 줄여 클로드", ["클로드"], 0.8)
    assert w and parse(w[0]).kind == "volume"
    w = find_wake("아 맞다 유튜브 꺼줘 클로드야", ["클로드"], 0.8)
    assert w and parse(w[0]).params.get("name") == "유튜브"


def K(t):
    return parse(t).kind


@pytest.mark.parametrize("said,kind", [("음 맞아", "yes"), ("흠 그래", "yes"), ("에 맞아요", "yes"), ("아 응", "yes"),
                                       ("아 아니 윤가놈", "fix"), ("음 아니", "no"), ("음", "")])
def test_confirm_with_hesitation(said, kind):
    assert confirm_reply.classify(said, K)[0] == kind, (said, confirm_reply.classify(said, K))


def test_hesitation_then_new_command_not_eaten():
    assert confirm_reply.classify("음 볼륨 줄여", K)[0] == ""          # 대답 아님 -> 기다림 풀고 새 명령으로
    assert confirm_reply.classify("어 볼륨 줄여", K) == ("new", "볼륨 줄여")


def _last():
    return {"name": "메모장", "at": time.time() - 5}


@pytest.mark.parametrize("said", ["저 창 닫아", "저거 꺼", "음 그니까 그거 꺼", "아 그 창 위로", "어 저 앱 꺼"])
def test_reference_variants(said):
    i = parse(said)
    r = refers.resolve(said, i, _last())
    assert r is not None and r.params["name"] == "메모장", (said, i, r)


@pytest.mark.parametrize("said", ["이 창 크게", "이거 꺼"])
def test_this_means_front_window_not_last(said):
    # '이 창·이거'는 지금 앞에 있는 창: 규칙대로 맨 앞 창 (방금 대상으로 바꾸지 않음)
    assert refers.resolve(said, parse(said), _last()) is None
