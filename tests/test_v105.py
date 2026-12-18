"""v.105: 끝에 이름을 붙여 부르기 ('볼륨 줄여 클로드') — 호출 판단 부류.

예전엔 '볼륨 줄여 클로드'가 '네'만 하고 명령을 버렸고, 앞말이 셋 넘으면 아예 못 깨어났음.
이야기하는 토씨('그거 클로드가')나 비슷한 낱말('클라우드')은 끝에 와도 부른 걸로 안 침.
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

import pytest  # noqa: E402

import addressed  # noqa: E402
import assistant as assistant_mod  # noqa: E402
from assistant import Assistant  # noqa: E402
from audio import Segment  # noqa: E402
from config import load_settings  # noqa: E402
from text_utils import find_wake  # noqa: E402

W = ["클로드"]


@pytest.mark.parametrize("text,cmd", [
    ("볼륨 줄여 클로드", "볼륨 줄여"),
    ("유튜브 꺼줘 클로드야", "유튜브 꺼줘"),
    ("오늘 날씨 어때 클로드", "오늘 날씨 어때"),
    ("윤가놈 최신 영상 틀어줘 클로드", "윤가놈 최신 영상 틀어줘"),
    ("야 볼륨 좀 올려 클로드야", "볼륨 좀 올려"),
    ("음악 틀어줘 클로드 클로드", "음악 틀어줘 클로드"),
])
def test_name_at_end_calls_with_command(text, cmd):
    w = find_wake(text, W)
    assert w and w[0] == cmd, (text, w)


@pytest.mark.parametrize("text", ["야 클로드", "저기 클로드", "클로드야", "클로드"])
def test_bare_call_is_still_wake_only(text):
    w = find_wake(text, W)
    assert w is not None and w[0] == "", (text, w)


@pytest.mark.parametrize("text", ["어제 사진 다 올렸어 클라우드", "그거 클로드가", "이거 만든 게 클로드는",
                                  "내가 어제 친구랑 얘기했는데 클로드한테"])
def test_end_mentions_and_lookalikes_do_not_call(text):
    w = find_wake(text, W)
    assert not (w and w[0]), (text, w)


def test_start_of_sentence_unchanged():
    assert find_wake("클로드 볼륨 줄여", W)[0] == "볼륨 줄여"
    assert find_wake("야 클로드 유튜브 켜줘", W)[0] == "유튜브 켜줘"
    assert find_wake("그래서 네가 말한 거 맞다고 했잖아", W) is None


def test_trailing_call_runs_command_when_asleep(monkeypatch):
    monkeypatch.setattr(assistant_mod, "save_settings", lambda s: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a._addr_gate = addressed.Gate(None)
    a.said, a.texts, a.fast = [], [], []
    a.speaker.say = lambda t: a.said.append(t)
    a.ui.show = lambda state, **k: None
    a.ui.hide = lambda: None
    a.handle_text = lambda text, follow_up: a.texts.append((text, follow_up))
    a._run_fast = lambda intent, text: a.fast.append((intent.kind, text))
    a._still_talking = lambda within=0.35: False
    a.awake_until = 0
    now = time.time()
    a.handle_segment(Segment("오늘 기분 어때 클로드", b"\0\0" * 1600, now - 1, now, now, conf=1.0))
    assert a.texts == [("오늘 기분 어때", False)] and "네" not in a.said
