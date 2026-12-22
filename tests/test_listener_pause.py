"""말하다 잠깐 쉬어도 끊기지 않는지 (가짜 마이크·가짜 Vosk 로 확인)."""
import json
import sys
import threading
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import audio  # noqa: E402

LOUD = (np.ones(800, dtype=np.int16) * 3000).tobytes()
QUIET = np.zeros(800, dtype=np.int16).tobytes()


def _run(blocks, endpoints, end_silence):
    """blocks: 소리 조각 목록, endpoints: Vosk 가 혼자 끊는 조각 번호 → 글자."""
    clock = {"t": 1000.0}
    fake_time = types.SimpleNamespace(time=lambda: clock["t"], sleep=lambda s: None)
    got = []
    listener = audio.Listener("x", on_segment=lambda seg: got.append(seg.text), end_silence=end_silence)

    class Rec:
        n = 0

        def __init__(self, *a):
            self.pending = ""

        def SetWords(self, v):
            pass

        def AcceptWaveform(self, data):
            i = Rec.n
            Rec.n += 1
            clock["t"] += 0.05
            if i in endpoints:
                self.pending = ""
                self.last = endpoints[i]
                return True
            if data == LOUD:
                self.pending = "말해"
            return False

        def Result(self):
            return json.dumps({"text": self.last})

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


def test_short_pause_does_not_cut():
    # 말(10) - 0.6초 쉼(12, 그 사이 Vosk 가 혼자 끊음) - 말(10) - 1.2초 쉼(24)
    blocks = [LOUD] * 10 + [QUIET] * 12 + [LOUD] * 10 + [QUIET] * 24
    got = _run(blocks, {20: "유튜브 켜서"}, end_silence=0.8)
    assert got == ["유튜브 켜서 말해"]


def test_long_pause_ends_sentence():
    blocks = [LOUD] * 10 + [QUIET] * 24
    got = _run(blocks, {}, end_silence=0.8)
    assert got == ["말해"]
