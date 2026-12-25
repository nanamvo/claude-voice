"""말 시작 잘림 (.133).

오류 종류: 말 첫 음절이 잘림.
1) '클로드' 부른 뒤 비서가 '네' 하는 동안 말을 시작하면 그 소리를 버려서 '유튜브 꺼'가 '튜브 꺼'로 들림.
   헤드셋·메아리 제거 중이면 스피커 소리가 마이크에 안 들어오니 '네' 동안에도 듣고, 말 끝 0.4초 꼬리도 없앰.
   스피커만 쓸 때는 메아리 때문에 그대로 (.119 '옛 소리 섞임' 막기 유지).
2) 잘려 들린 이름 ('튜브 꺼', '롬 꺼', '카오톡 열어', '륨 줄여')을 문장 맨 앞 한 음절만 빠진 경우에 한해 되살림.
+ 12/16 실제 실패 세 문장 다시 돌리기."""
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

import live_vocab  # noqa: E402
from commands import parse, repair_clipped  # noqa: E402


@pytest.mark.parametrize("s,kind,name", [
    ("튜브 꺼", "close_app", "유튜브"), ("롬 꺼", "close_app", "크롬"), ("톡 열어", "open_app", "카톡"),
    ("카오톡 열어", "open_app", "카카오톡"), ("튜브 앱 틀어줘", "switch_window", "유튜브"), ("팀 켜", "open_app", "스팀")])
def test_clipped_head_names(s, kind, name):
    i = parse(s)
    assert i.kind == kind and i.params.get("name") == name, (s, i)


def test_clipped_volume():
    assert parse("륨 줄여").kind == "volume"


def test_clipped_youtube_search():
    i = parse("튜브에서 윤가놈 틀어줘")
    assert i.kind == "youtube" and i.params["query"] == "윤가놈"


@pytest.mark.parametrize("s", ["저 꺼줘", "다음 영상", "롬", "튜브", "브 꺼", "시 꺼줘", "음 줄여", "유튜브 꺼", "크롬 꺼",
                               "그거 꺼"])
def test_not_repaired(s):
    assert repair_clipped(s) == s, s


# ---------------------------------------------------------------- '네' 동안 듣기
from test_flow import make  # noqa: E402


def _a(no_echo):
    a = make()
    a._no_echo = lambda: no_echo
    return a


def test_headset_listens_during_ack():
    a = _a(True)
    a.speaker.speaking.set()
    a.speaker.current = "네"
    try:
        assert not a._muted()
    finally:
        a.speaker.speaking.clear()


def test_headset_still_muted_for_long_reply():
    a = _a(True)
    a.speaker.speaking.set()
    a.speaker.current = "유튜브에서 윤가놈 영상을 틀어 드릴게요."
    try:
        assert a._muted()
    finally:
        a.speaker.speaking.clear()


def test_speakers_muted_during_ack():
    a = _a(False)
    a.speaker.speaking.set()
    a.speaker.current = "네"
    try:
        assert a._muted()
    finally:
        a.speaker.speaking.clear()


def test_tail_only_with_speakers():
    a = _a(False)
    a.speaker.last_spoke_end = time.time() - 0.2
    assert a._muted()
    b = _a(True)
    b.speaker.last_spoke_end = time.time() - 0.2
    assert not b._muted()


def test_no_echo_cached(monkeypatch):
    a = make()
    calls = []
    monkeypatch.setattr(a, "_headset", lambda: calls.append(1) or True)
    for _ in range(50):
        a._no_echo()
    assert len(calls) == 1


# ---------------------------------------------------------------- 12/16 실제 실패 세 문장
def test_real_1216_again():
    assert parse("잘못 틀어진 것만 닫아줘").kind == "close_recent"
    i = parse("유튜브 앱 틀어줘")
    assert i.kind == "switch_window" and i.params["name"] == "유튜브"
    assert live_vocab.snap("윤관홍", ["윤가놈"])["name"] == "윤가놈"
