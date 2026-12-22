"""말 끝 판단: '유튜브… 그 노래 틀어줘'처럼 이름만 말하고 잠깐 멈추면 끊지 않고 더 기다림.
'다음'·'응'처럼 혼자서 다 끝난 말은 바로 넘김('음'으로 끝나도)."""
import json
import os
import sys
import tempfile
import types
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import audio  # noqa: E402

LOUD = (np.ones(800, dtype=np.int16) * 3000).tobytes()
QUIET = np.zeros(800, dtype=np.int16).tobytes()


@pytest.mark.parametrize("said", ["유튜브", "크롬", "윤가놈", "유튜브 그", "윤가놈 영상", "그거", "소리", "유튜브에서"])
def test_bare_name_waits(said):
    assert audio.wants_more(said), said


@pytest.mark.parametrize("said", ["다음", "응 다음", "그 다음", "다음 거", "멈춰", "볼륨 줄여", "유튜브 꺼", "메모장 켜", "안녕",
                                  "고마워", "응", "오늘 날씨 어때", "지금 몇 시야", "볼륨 50", "클로드"])
def test_finished_short_ones_go_now(said):
    assert not audio.wants_more(said), said


def _run(blocks, words):
    """words: 소리 덩어리 순서대로 Vosk 가 보여 줄 글자."""
    clock = {"t": 1000.0}
    fake_time = types.SimpleNamespace(time=lambda: clock["t"], sleep=lambda s: None)
    got = []
    listener = audio.Listener("x", on_segment=lambda seg: got.append(seg.text), end_silence=0.8, more_silence=1.4,
                              want_all=lambda: True)
    state = {"chunk": -1, "prev_loud": False}

    class Rec:
        def __init__(self, *a):
            self.pending = ""

        def SetWords(self, v):
            pass

        def AcceptWaveform(self, data):
            clock["t"] += 0.05
            loud = data == LOUD
            if loud and not state["prev_loud"]:
                state["chunk"] += 1
            state["prev_loud"] = loud
            if loud and 0 <= state["chunk"] < len(words):
                self.pending = words[state["chunk"]]
            return False

        def Result(self):
            return json.dumps({"text": ""})

        def PartialResult(self):
            return json.dumps({"partial": self.pending})

        def FinalResult(self):
            return json.dumps({"text": self.pending})

    class Stream:
        def __init__(self, callback=None, **kw):
            for b in blocks:
                callback(b, 800, None, None)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            listener.stop()
            return False

    vosk = types.SimpleNamespace(KaldiRecognizer=Rec, Model=lambda p: None, SetLogLevel=lambda v: None)
    sd = types.SimpleNamespace(RawInputStream=Stream)
    old = {k: sys.modules.get(k) for k in ("vosk", "sounddevice")}
    sys.modules["vosk"], sys.modules["sounddevice"] = vosk, sd
    old_time = audio.time
    audio.time = fake_time
    real_get = listener._q.get

    def get(timeout=None):
        if listener._q.empty():
            listener.stop()
            raise audio.queue.Empty
        return real_get(timeout=timeout)

    listener._q.get = get
    try:
        listener.run()
    finally:
        audio.time = old_time
        for k, v in old.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    return got


def test_pause_after_name_not_cut():
    # '유튜브' - 1초 멈춤 - '그 노래 틀어줘' : 예전엔 '유튜브'만 먼저 넘어가 앞부분만 실행됐음
    blocks = [LOUD] * 8 + [QUIET] * 20 + [LOUD] * 12 + [QUIET] * 34
    got = _run(blocks, ["유튜브", "유튜브 그 노래 틀어줘"])
    assert got == ["유튜브 그 노래 틀어줘"], got


def test_finished_command_still_quick():
    # '다음' - 1초 멈춤 - '볼륨 줄여' : 둘은 따로
    blocks = [LOUD] * 6 + [QUIET] * 20 + [LOUD] * 8 + [QUIET] * 34
    got = _run(blocks, ["다음", "볼륨 줄여"])
    assert len(got) == 2 and got[0] == "다음", got
