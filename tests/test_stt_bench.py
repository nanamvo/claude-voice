"""받아쓰기 엔진 비교: 문장을 따라 읽으면 모델별로 재고, 고르면 바꾸는지."""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import stt_bench  # noqa: E402
from assistant import Assistant  # noqa: E402
from audio import Segment  # noqa: E402
from commands import parse  # noqa: E402
from config import data_dir, load_settings  # noqa: E402

AUDIO = b"\x00\x01" * 16000  # 1초


def test_cer():
    assert stt_bench.cer("왜 말귀를 못 알아들어", "왜 말귀를 못알아들어.") == 0
    assert 0 < stt_bench.cer("왜 말귀를 못 알아들어", "왜 맑기를 못 알아들어") < 0.3
    assert stt_bench.cer("유희왕", "") == 1


def test_josa():
    assert stt_bench.eun("터보") == "터보는" and stt_bench.eun("스몰") == "스몰은"
    assert stt_bench.euro("한국어 터보") == "한국어 터보로" and stt_bench.euro("스몰") == "스몰로"


def test_parse():
    for t in ("받아쓰기 비교해줘", "음성 인식 테스트 해 줘", "받아쓰기 엔진 비교해 봐"):
        assert parse(t).kind == "stt_bench", t


class FakeSTT:
    """small 은 빠르지만 틀리고, 한국어 터보는 조금 느리지만 맞게 받아씀."""
    def __init__(self, size):
        self.size, self.ready, self.error, self._model = size, threading.Event(), None, object()
        self.ref = None

    def load(self):
        if self.size == "large-v3-turbo":
            self.error = "다운로드 실패"
            return
        self.ready.set()

    def transcribe(self, audio):
        time.sleep(0.002 if self.size == "small" else 0.02)
        return "왜 맑기를 못 알아들어" if self.size == "small" else FakeSTT.answer


def test_run_and_pick(tmp_path):
    FakeSTT.answer = "왜 말귀를 못 알아들어"
    clips = [("왜 말귀를 못 알아들어", AUDIO)]
    res = stt_bench.run(clips, stt_bench.candidates("small"), tmp_path, make_stt=FakeSTT)
    by = {r.size: r for r in res}
    assert by["large-v3-turbo"].failed
    assert by["large-v3-turbo-ko"].accuracy_pct == 100
    best = stt_bench.pick_best(res)
    assert best.size == "large-v3-turbo-ko"
    line = stt_bench.summary_line(res, best, "small")
    assert "터보는 준비하지 못했어요" in line and "한국어 터보가 제일 나아요. 이걸로 바꿀까요?" in line
    assert (tmp_path / "stt_benchmark.csv").exists()


def test_close_accuracy_prefers_faster(tmp_path):
    a = stt_bench.Result("small", ms=[300], errors=[0.02])
    b = stt_bench.Result("large-v3-turbo-ko", ms=[1200], errors=[0.0])
    assert stt_bench.pick_best([a, b]).size == "small"


def _assistant(monkeypatch):
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    return a


def test_guided_flow_and_switch(monkeypatch):
    a = _assistant(monkeypatch)
    runs = {}

    def fake_run(clips, sizes, out, reuse=None, **kw):
        runs["clips"], runs["sizes"] = clips, sizes
        return [stt_bench.Result("large-v3-turbo-ko", ms=[900], errors=[0.0])]
    monkeypatch.setattr(stt_bench, "run", fake_run)
    switched = {}
    monkeypatch.setattr(a, "_switch_stt", lambda size: switched.setdefault("size", size))
    monkeypatch.setattr(threading, "Thread", lambda target, args=(), **kw: type(
        "T", (), {"start": lambda self: target(*args)})())

    a.handle_text("받아쓰기 비교해줘", follow_up=False)
    assert a.bench and any("첫 번째 문장이에요" in t for t in a.said)
    a.handle_segment(Segment("", b"\x00" * 100, 0, 0))          # 너무 짧음 -> 다시
    assert any("한 번 더 또렷하게" in t for t in a.said)
    n = len(stt_bench.SENTENCES) + len(stt_bench.FAST_SENTENCES)
    for i in range(n):
        a.handle_segment(Segment("아무 말", AUDIO, 0, 0))
    assert len(runs["clips"]) == n
    assert runs["sizes"][0] == "large-v3-turbo-ko" or "large-v3-turbo-ko" in runs["sizes"]
    assert a.bench is None
    assert a.pending == {"type": "stt_switch", "size": "large-v3-turbo-ko"}
    assert (data_dir() / "stt_bench" / "clip_1.wav").exists()
    a.handle_text("응", follow_up=True)
    assert switched["size"] == "large-v3-turbo-ko"


def test_stop_word(monkeypatch):
    a = _assistant(monkeypatch)
    a.handle_text("받아쓰기 비교해줘", follow_up=False)
    a.handle_segment(Segment("그만", AUDIO, 0, 0))
    assert a.bench is None and any("그만둘게요" in t for t in a.said)
