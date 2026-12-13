"""메아리 제거(스피커 소리 지우기)와 목소리 고르기."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import numpy as np  # noqa: E402

import aec  # noqa: E402
import voices  # noqa: E402
from assistant import Assistant  # noqa: E402
from config import load_settings  # noqa: E402
from tts import Speaker  # noqa: E402


class FakeAPM:
    """기준 소리를 그대로 빼는 가짜 처리기 (진짜 WebRTC 대신)."""
    def __init__(self):
        self.ref = None

    def process_reverse_stream(self, frame):
        self.ref = np.frombuffer(bytes(frame), dtype=np.int16).astype(np.int32)

    def process_stream(self, frame):
        mic = np.frombuffer(bytes(frame), dtype=np.int16).astype(np.int32)
        out = np.clip(mic - self.ref, -32768, 32767).astype(np.int16).tobytes()
        frame[:] = out


def test_echo_is_removed_and_tail_kept():
    ec = aec.EchoCanceller(apm=FakeAPM(), start_loopback=False)
    far = (np.random.default_rng(1).standard_normal(800) * 3000).astype(np.int16)
    ec.push_reference(far.tobytes())
    out = ec.process(far.tobytes())
    assert np.abs(np.frombuffer(out, dtype=np.int16)).max() == 0
    assert ec.cancelling()
    odd = far[:170].tobytes()                      # 10ms 로 안 나눠지는 끝부분은 그대로
    assert len(ec.process(odd)) == len(odd)


def test_no_reference_passes_speech_through():
    ec = aec.EchoCanceller(apm=FakeAPM(), start_loopback=False)
    sp = (np.sin(np.arange(800) / 10) * 5000).astype(np.int16).tobytes()
    assert ec.process(sp) == sp
    assert not ec.cancelling()


def test_failure_falls_back_to_raw_mic():
    class Broken:
        def process_reverse_stream(self, f):
            raise RuntimeError("boom")
    ec = aec.EchoCanceller(apm=Broken(), start_loopback=False)
    data = bytes(range(200)) * 8
    assert ec.process(data) == data
    assert not ec.enabled and not ec.cancelling()


def test_install_is_skipped_in_tests_and_when_off():
    called = []
    assert aec.ensure_installed({"echo_cancel": False}, lambda: called.append(1)) is False
    assert aec.ensure_installed({}, lambda: called.append(1)) in (True, False)
    assert not called


def test_install_retry_limits():
    now = time.time()
    assert aec.may_try(now, {})
    assert not aec.may_try(now, {"tries": [now - 3600]})              # 6시간 안에 또 하지 않음
    assert aec.may_try(now, {"tries": [now - 7 * 3600]})
    assert not aec.may_try(now, {"tries": [now - 8 * 3600, now - 20 * 3600, now - 30 * 3600]})  # 일주일 3번


def test_status_text_mentions_fallback():
    assert "꺼져" in aec.status_text({"echo_cancel": False})
    assert aec.status_text({})


def _assistant():
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.speaker.say = lambda t: None
    a.stopped = 0
    real = a.speaker.interrupt

    def interrupt(hush=1.5):
        a.stopped += 1
        real(hush)
    a.speaker.interrupt = interrupt
    return a


def test_stop_word_alone_works_on_speakers_when_echo_is_cancelled():
    a = _assistant()
    a.speaker.current = "오늘 서울은 맑아요."
    a._extend()
    a._headset = lambda: False
    a._on_barge("맑아 그만", 3.0)
    assert a.stopped == 0                       # 메아리 제거 없으면 그대로 안 멈춤

    class On:
        def cancelling(self):
            return True
    a.aec = On()
    a._on_barge("맑아 그만", 3.0)
    assert a.stopped == 1


def test_default_setting_is_on():
    assert load_settings().get("echo_cancel") is True


# ------------------------------------------------------------------ 목소리
def test_voice_list_from_microsoft():
    items = [
        {"ShortName": "ko-KR-SunHiNeural", "Locale": "ko-KR", "Gender": "Female"},
        {"ShortName": "ko-KR-InJoonNeural", "Locale": "ko-KR", "Gender": "Male"},
        {"ShortName": "en-US-AvaMultilingualNeural", "Locale": "en-US", "Gender": "Female"},
        {"ShortName": "en-US-GuyNeural", "Locale": "en-US", "Gender": "Male"},   # 한국어 못 읽음
        {"ShortName": "ja-JP-NanamiNeural", "Locale": "ja-JP", "Gender": "Female"},
    ]
    pairs = voices.from_edge_list(items)
    names = [p[0] for p in pairs]
    assert names == ["ko-KR-SunHiNeural", "ko-KR-InJoonNeural", "en-US-AvaMultilingualNeural"]
    assert "선희" in pairs[0][1] and "기본" in pairs[0][1]
    assert "외국인 억양" in pairs[2][1]


def test_all_voices_has_many_and_local_last():
    pairs = voices.all_voices()
    assert len(pairs) >= 10
    assert pairs[-1][0] == voices.LOCAL
    for _name, v, _r, _p in voices.PRESETS:
        assert v in [p[0] for p in voices.BASE + voices.SUPERTONIC]


def test_rate_pitch_strings_are_clamped():
    assert voices.rate_str(10) == "+10%" and voices.rate_str(-99) == "-30%"
    assert voices.pitch_str(-4.4) == "-4Hz" and voices.pitch_str(99) == "+20Hz"
    assert voices.parse_rate("+15%") == 15 and voices.parse_rate("이상") == 10
    assert voices.parse_pitch("-8Hz") == -8


def test_pitch_changes_cache_and_local_never_goes_online():
    a = Speaker("ko-KR-SunHiNeural", "+10%", 0.6)
    b = Speaker("ko-KR-SunHiNeural", "+10%", 0.6, "-8Hz")
    assert a._cache_file("안녕") != b._cache_file("안녕")
    assert a.pitch == "+0Hz"
    loc = Speaker("local", "+10%", 0.6)
    assert loc._synth("안녕") is None


def test_slow_or_broken_synth_leaves_no_half_file(monkeypatch):
    import asyncio
    import types
    sp = Speaker("ko-KR-SunHiNeural", "+10%", 0.6)
    sp.synth_timeout = 0.2

    class Slow:
        def __init__(self, text, voice, rate=None, pitch=None):
            pass

        async def save(self, path):
            Path(path).write_bytes(b"half")
            await asyncio.sleep(2)
    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=Slow))
    t = time.time()
    assert sp._synth("느린 서버 시험") is None
    assert time.time() - t < 1.5
    assert not sp._cache_file("느린 서버 시험").exists()
