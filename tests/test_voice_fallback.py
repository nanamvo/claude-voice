"""고른 목소리 대신 다른 목소리를 쓰면: 같은 성별로, 이유를 한 번만 알리고, 실제 쓰는 목소리를 기록."""
import json
import os
import sys
import tempfile
import types
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import numpy as np  # noqa: E402

import supertonic_tts as st  # noqa: E402
import voices  # noqa: E402
from config import data_dir  # noqa: E402
from tts import Speaker  # noqa: E402


def _edge(monkeypatch, used, fail=False):
    class FakeComm:
        def __init__(self, text, voice, rate, pitch):
            if fail:
                raise RuntimeError("offline")
            used.append(voice)

        async def save(self, path):
            Path(path).write_bytes(b"ID3fake")
    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=FakeComm))


class FakeEngine:
    sample_rate = 44100

    def __init__(self):
        self.styles = []

    def get_voice_style(self, voice_name):
        self.styles.append(voice_name)
        return voice_name

    def synthesize(self, text, voice_style, total_steps, speed, silence_duration, lang):
        return np.zeros((1, 4410), dtype=np.float32), np.array([0.1])


def test_male_supertonic_not_ready_uses_male_voice_and_tells_once(monkeypatch):
    used, told = [], []
    _edge(monkeypatch, used)
    monkeypatch.setattr(st, "ready", lambda: False)
    sp = Speaker("supertonic:M1", "+0%", 0.6)
    sp.on_fallback = told.append
    sp.record_status = True
    sp._synth("첫 문장이에요.")
    sp._synth("두 번째 문장이에요.")
    assert used == ["ko-KR-InJoonNeural", "ko-KR-InJoonNeural"]
    assert len(told) == 1 and "받는 중" in told[0] and "인준" in told[0]
    d = json.loads((data_dir() / "voice_status.json").read_text(encoding="utf-8"))
    assert d["chosen"] == "supertonic:M1" and d["used"] == "ko-KR-InJoonNeural" and d["reason"]


def test_chosen_voice_used_means_no_notice(monkeypatch):
    used, told = [], []
    _edge(monkeypatch, used)
    sp = Speaker("ko-KR-InJoonNeural", "+0%", 0.6)
    sp.on_fallback = told.append
    sp._synth("그대로 말해요.")
    assert used == ["ko-KR-InJoonNeural"] and told == [] and sp.used_voice == "ko-KR-InJoonNeural"


def test_internet_voice_fails_uses_supertonic_before_windows_voice(monkeypatch):
    told = []
    _edge(monkeypatch, [], fail=True)
    sp = Speaker("ko-KR-InJoonNeural", "+0%", 0.6)
    eng = FakeEngine()
    sp.supertonic_engine = eng
    sp.on_fallback = told.append
    p = sp._synth("인터넷이 끊겼어요.")
    assert p and p.suffix == ".wav" and eng.styles == ["M1"]
    assert sp.used_voice == "supertonic:M1" and len(told) == 1 and "인터넷" in told[0]


def test_windows_voice_fallback_is_recorded_and_told(monkeypatch):
    told, spoken = [], []
    _edge(monkeypatch, [], fail=True)
    monkeypatch.setattr(st, "ready", lambda: False)
    sp = Speaker("ko-KR-SunHiNeural", "+0%", 0.6)
    sp.on_fallback = told.append
    monkeypatch.setattr(sp, "_sapi_env", lambda t: spoken.append(t))
    sp.say("안녕하세요.")
    sp.say("또 말해요.")
    assert spoken == ["안녕하세요.", "또 말해요."]
    assert sp.used_voice == "local" and len(told) == 1 and "PC 안" in told[0]


def test_name_of_and_settings_line(monkeypatch):
    assert voices.name_of("ko-KR-InJoonNeural") == "인준"
    assert voices.name_of("local") == "PC 안"
    (data_dir() / "voice_status.json").write_text(json.dumps(
        {"chosen": "supertonic:F1", "used": "ko-KR-SunHiNeural", "reason": "아직 받는 중이라"}), encoding="utf-8")
    try:
        import settings_gui
    except Exception:  # tkinter 가 없는 환경
        return
    line = settings_gui.voice_status_text("supertonic:F1")
    assert "선희" in line and "받는 중" in line
    assert "다음에 말할 때" in settings_gui.voice_status_text("ko-KR-InJoonNeural")


def test_preview_speaker_does_not_record_status(monkeypatch):
    _edge(monkeypatch, [])
    path = data_dir() / "voice_status.json"
    path.unlink(missing_ok=True)
    Speaker("ko-KR-InJoonNeural", "+0%", 0.6)._synth("들어보기")
    assert not path.exists()
