"""비서가 말하는 도중 분명한 짧은 명령을 끼어들어 말하면 멈추고 그 명령을 함('볼륨 줄여', '다음 거', '유튜브 꺼').
맞장구·비서가 읽는 문장 속 말·사람끼리 대화는 그대로. 끼어든 명령이 꼬리로 다시 들려도 두 번 안 함.
.121 말 끝 판단의 새 변형('유튜브 그 뭐냐… 꺼줘', '카톡… 열어줘')."""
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
from config import load_settings  # noqa: E402


def _talking(monkeypatch, headset=True):
    monkeypatch.setattr(assistant_mod, "save_settings", lambda s: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a._addr_gate = addressed.Gate(None)
    a.stopped, a.fast = [], []
    monkeypatch.setattr(a, "_barge", lambda text, end: a.stopped.append(end))
    a._run_fast = lambda intent, text: a.fast.append((intent.kind, dict(intent.params)))
    a._headset = lambda: headset
    a._aec_on = lambda: False
    a.speaker.current = "오늘 서울은 맑고 낮 기온은 12도예요. 다음 주에는 비 소식이 있어요."
    return a


@pytest.mark.parametrize("heard,kind", [("볼륨 줄여", "volume"), ("소리 좀 줄여", "volume"), ("다음 영상", "media"),
                                        ("유튜브 꺼", "close_app"), ("어 볼륨 줄여", "volume")])
def test_command_during_speech_stops_and_runs(monkeypatch, heard, kind):
    a = _talking(monkeypatch)
    a._on_barge(heard, 3.0)
    assert a.stopped == [False] and a.fast and a.fast[0][0] == kind, (heard, a.stopped, a.fast)


@pytest.mark.parametrize("heard", ["응 그렇구나", "아하", "낮 기온은 12도예요", "다음 주에는 비 소식", "오 대박"])
def test_backchannel_or_own_words_keep_talking(monkeypatch, heard):
    a = _talking(monkeypatch)
    a._on_barge(heard, 3.0)
    assert a.stopped == [] and a.fast == [], heard


def test_speakers_without_headset_do_not_barge_on_command(monkeypatch):
    a = _talking(monkeypatch, headset=False)
    a._on_barge("볼륨 줄여", 3.0)
    assert a.stopped == [] and a.fast == []          # 스피커 소리를 내 말로 착각하지 않게 (호출어는 그대로 됨)


def test_quiet_voice_does_not_barge(monkeypatch):
    a = _talking(monkeypatch)
    a._on_barge("볼륨 줄여", 1.2)
    assert a.fast == []


def test_people_talking_mode_needs_a_call(monkeypatch):
    a = _talking(monkeypatch)
    a._gate().chatter_until = time.time() + 60
    a._on_barge("볼륨 줄여", 3.0)
    assert a.fast == []
    a._gate().called()
    a._on_barge("볼륨 줄여", 3.0)
    assert a.fast and a.fast[0][0] == "volume"


def test_tail_of_barged_command_not_run_twice(monkeypatch):
    a = _talking(monkeypatch)
    a._barge_at = time.time()
    a._barge_cmd = ("볼륨줄여", time.time())
    assert a._barge_leftover("볼륨 줄여")
    assert a._barge_leftover("줄여")
    assert not a._barge_leftover("유튜브 틀어줘")


# ---------------------------------------------------------------- 말 끝 판단 새 변형
@pytest.mark.parametrize("partial", ["유튜브 그 뭐냐", "카톡", "카톡을", "크롬 좀", "디스코드 그거", "윤가놈 그 영상", "메모장은",
                                     "크롬 창", "음악"])
def test_pause_variants_wait(partial):
    assert audio.wants_more(partial), partial
