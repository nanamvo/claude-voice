"""대답 도중 '클로드, 그만'으로 멈추기 (스피커 소리는 무시)."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import audio  # noqa: E402
from assistant import Assistant  # noqa: E402
from audio import Segment  # noqa: E402
from config import load_settings  # noqa: E402


class FakeRec:
    def __init__(self, script):
        self.script = script

    def AcceptWaveform(self, data):
        return False

    def PartialResult(self):
        return json.dumps({"partial": self.script.pop(0) if self.script else ""})


def test_barge_watch_ratio_and_reset():
    got = []
    script = ["", "", "", "", "", "", "오늘 날씨는", "오늘 날씨는 맑고", "", "", "오늘 날씨는 맑고 클로드 그만"]
    w = audio.BargeWatch(lambda: FakeRec(script), lambda t, r: got.append((t, round(r, 1))))
    t = 100.0
    for i in range(5):                       # 스피커 소리만 (크기 1000 근처)
        w.feed(b"", 1000, t); t += 0.05
    for i in range(6):                       # 사람이 크게 끼어듦 (0.25초 넘게)
        w.feed(b"", 3000, t); t += 0.05
    assert got[0][0] == "오늘 날씨는" and got[0][1] < 1.3
    assert got[-1][0].endswith("클로드 그만") and got[-1][1] >= 2.0
    # 사람 소리 없이 3초가 지나면 들은 것(스피커 소리)을 비움
    w.feed(b"", 1000, t + 4)
    assert w.last_text == "" and w.peak == 0


def _assistant():
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    a.stopped = 0
    real = a.speaker.interrupt

    def interrupt(hush=1.5):
        a.stopped += 1
        real(hush)
    a.speaker.interrupt = interrupt
    return a


def test_wake_word_stops_and_listens():
    a = _assistant()
    a.speaker.current = "오늘 서울은 맑고 낮 기온은 12도예요."
    a._extend()
    a._on_barge("오늘 서울은 클로드", 1.6)
    assert a.stopped == 1 and a.awake and a.brain.cancel.is_set()


def test_wake_stop_ends_conversation():
    a = _assistant()
    a.speaker.current = "오늘 서울은 맑아요."
    a._extend()
    a._on_barge("클로드 그만", 1.8)
    assert a.stopped == 1 and not a.awake


def test_echo_is_ignored():
    a = _assistant()
    # 비서 자신이 '클로드'를 말하는 중이면 그 소리로 멈추지 않음
    a.speaker.current = "저는 클로드예요. 무엇을 도와드릴까요?"
    a._on_barge("저는 클로드", 1.6)
    assert a.stopped == 0
    # 사람 목소리가 스피커보다 크지 않으면 무시
    a.speaker.current = "오늘 서울은 맑아요."
    a._on_barge("클로드", 1.0)
    assert a.stopped == 0
    # '그만'이 지금 읽는 문장에 있으면 스피커 소리
    a.speaker.current = "이제 그만 쉬셔도 돼요."
    a._on_barge("이제 그만", 3.0)
    assert a.stopped == 0


def test_stop_word_alone_needs_loud_voice():
    a = _assistant()
    a.speaker.current = "오늘 서울은 맑아요."
    a._extend()
    a._headset = lambda: False
    a._on_barge("맑아 그만", 3.0)            # 스피커로 들을 땐 '그만'만으로는 안 멈춤
    assert a.stopped == 0
    a._headset = lambda: True
    a._on_barge("맑아 그만", 1.5)
    assert a.stopped == 0
    a._on_barge("맑아 그만", 2.5)
    assert a.stopped == 1 and not a.awake
    a.settings["barge_in"] = False
    a._barge_at = 0
    a._on_barge("클로드 그만", 3.0)
    assert a.stopped == 1


def test_rest_of_reply_is_hushed_and_leftover_ignored():
    a = _assistant()
    a.speaker.current = "길게 설명할게요."
    a._extend()
    a._on_barge("클로드 그만", 2.0)
    a._say("남은 대답 문장")                 # 같은 대답의 남은 말은 하지 않음
    assert a.said == []
    a.handle_segment(Segment("클로드 그만", b"", time.time(), time.time()))
    assert a.said == [] and not a.awake      # "네, 들어갈게요" 같은 말도 안 함
