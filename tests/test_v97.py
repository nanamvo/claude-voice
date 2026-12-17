"""이름 붙은 창 올리기·내리기, '다음꺼'의 '꺼', 지시어 닫기 (실제 실패 종류: '유튜브 앱 창 위로', '잘못 틀어진 것만 닫아줘'가 전부 닫음)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

from commands import parse  # noqa: E402

APPS = ["크롬", "카톡", "엑셀", "디스코드", "메모장", "스팀"]
FRONT = ["{} 창 위로", "{} 앞으로", "{} 앞으로 가져와", "{} 창 맨 앞으로", "{} 좀 앞으로 띄워 줘", "{} 창 위로 올려 줘"]
DOWN = ["{} 창 내려", "{} 최소화", "{} 창 내려줘", "{} 숨겨", "{} 창 뒤로 보내", "{} 좀 최소화 해 줘"]


@pytest.mark.parametrize("app", APPS)
@pytest.mark.parametrize("pat", FRONT)
def test_named_front(app, pat):
    i = parse(pat.format(app))
    assert i.kind == "switch_window" and i.params["name"] == app, i


@pytest.mark.parametrize("app", APPS + ["유튜브"])
@pytest.mark.parametrize("pat", DOWN)
def test_named_down(app, pat):
    i = parse(pat.format(app))
    assert i.kind == "window" and i.params["op"] == "min" and i.params["name"] == app, i


@pytest.mark.parametrize("t", ["엑셀 최대화", "크롬 창 크게", "메모장 창 최대화 해 줘"])
def test_named_max(t):
    i = parse(t)
    assert i.kind == "window" and i.params["op"] == "max"


@pytest.mark.parametrize("t,kind", [
    ("소리 키워", "volume"), ("볼륨 크게", "volume"), ("유튜브 앞으로 10초", "yt_key"), ("유튜브 10초 앞으로", "yt_key"),
    ("그 창 최소화", "window"), ("이 창 내려", "window"), ("유튜브 앞으로 와", "switch_window"), ("카톡 꺼", "close_app"),
    ("자막 켜", "yt_key"),
])
def test_not_stolen(t, kind):
    i = parse(t)
    assert i.kind == kind, (t, i)
    if t in ("그 창 최소화", "이 창 내려"):
        assert not i.params.get("name")


@pytest.mark.parametrize("t,kind", [
    ("다음꺼", "media"), ("다음꺼 틀어", "media"), ("다음꺼 틀어줘", "media"), ("이전꺼", "media"),
])
def test_possessive_kkeo(t, kind):
    assert parse(t).kind == kind


@pytest.mark.parametrize("t", ["잘못 틀어진 것만 닫아줘", "방금 연 거 닫아", "새로 뜬 창 꺼", "실수로 켠 유튜브만 닫아 줘",
                               "마지막에 연 창 닫아", "엉뚱한 거 꺼줘"])
def test_recent_close_everywhere(t):
    assert parse(t).kind == "close_recent"


@pytest.mark.parametrize("t", ["클로드 유튜브 10초 앞으로 빨리", "어 영상 30초 뒤로 좀", "동영상 전체화면", "유튜브 전체 화면 해 줘"])
def test_subject_with_wake_and_filler(t):
    assert parse(t).kind in ("yt_key", "window")
