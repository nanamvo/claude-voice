"""알림(남이 보낸 글) 목소리와, 설정 저장이 서로 덮어쓰지 않는지."""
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

import config  # noqa: E402
import supertonic_tts as st  # noqa: E402
from config import data_dir  # noqa: E402
from tts import Speaker  # noqa: E402


class FakeEngine:
    sample_rate = 44100

    def __init__(self):
        self.styles = []

    def get_voice_style(self, voice_name):
        self.styles.append(voice_name)
        return voice_name

    def synthesize(self, text, voice_style, total_steps, speed, silence_duration, lang):
        return np.zeros((1, 4410), dtype=np.float32), np.array([0.1])


def _edge(monkeypatch, used, fail=False):
    class FakeComm:
        def __init__(self, text, voice, rate, pitch):
            if fail:
                raise RuntimeError("offline")
            used.append((text, voice, rate, pitch))

        async def save(self, path):
            Path(path).write_bytes(b"ID3fake")
    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=FakeComm))


def test_notify_voice_follows_gender_and_setting():
    sp = Speaker("ko-KR-SunHiNeural", "+12%", 0.6)
    assert sp.notify_voice_for() == "supertonic:F1"
    sp.notify_voice = "supertonic:F3"
    assert sp.notify_voice_for() == "supertonic:F3"
    sp.notify_voice = "엉뚱한값"
    assert sp.notify_voice_for() == "supertonic:F1"
    assert Speaker("ko-KR-InJoonNeural", "+0%", 0.6).notify_voice_for() == "supertonic:M1"
    assert Speaker("supertonic:M4", "+0%", 0.6).notify_voice_for() == "supertonic:M4"


def test_notification_uses_chosen_voice_by_default():
    assert Speaker("ko-KR-SunHiNeural", "+12%", 0.6).notify_online is True
    import config as _c
    assert _c.load_defaults()["notify_mode"] == "chosen"


def test_notification_stays_on_pc_when_switched_off_and_is_logged(monkeypatch):
    used, played = [], []
    _edge(monkeypatch, used)
    sp = Speaker("ko-KR-SunHiNeural", "+12%", 0.6)
    sp.record_status = True
    eng = FakeEngine()
    sp.supertonic_engine = eng
    sp.notify_voice = "supertonic:F2"
    sp.notify_online = False
    monkeypatch.setattr(sp, "_play_mp3", lambda p: played.append(p))
    sp.say_local("민수: 내일 몇 시에 봐?")
    assert used == [] and eng.styles == ["F2"] and len(played) == 1
    assert not played[0].exists()          # 남이 쓴 글로 만든 소리는 지움
    d = json.loads((data_dir() / "voice_status.json").read_text(encoding="utf-8"))
    assert d["notify"] == "supertonic:F2"


def test_notification_can_use_chosen_voice_when_switched_on(monkeypatch):
    used, played = [], []
    _edge(monkeypatch, used)
    sp = Speaker("ko-KR-SunHiNeural", "+12%", 0.6, pitch="+4Hz")
    sp.notify_online = True
    sp.supertonic_engine = FakeEngine()
    monkeypatch.setattr(sp, "_play_mp3", lambda p: played.append(p))
    sp.say_local("알림 글")
    assert [u[1:] for u in used] == [("ko-KR-SunHiNeural", "+12%", "+4Hz")]
    assert len(played) == 1 and not played[0].exists()


def test_notification_online_failure_falls_back_to_pc_voice(monkeypatch):
    played = []
    _edge(monkeypatch, [], fail=True)
    sp = Speaker("ko-KR-SunHiNeural", "+12%", 0.6)
    sp.notify_online = True
    eng = FakeEngine()
    sp.supertonic_engine = eng
    monkeypatch.setattr(sp, "_play_mp3", lambda p: played.append(p))
    sp.say_local("알림 글")
    assert eng.styles == ["F1"] and len(played) == 1


def test_settings_save_does_not_overwrite_newer_voice(tmp_path, monkeypatch):
    """설정 창이 목소리를 바꿔 저장한 뒤, 오래 켜져 있던 앱이 다른 값을 저장해도 목소리가 되돌아가지 않음."""
    monkeypatch.setenv("CLAUDE_VOICE_DATA", str(tmp_path))
    old = config.load_settings()                 # 앱이 켜질 때 읽은 설정
    gui = config.load_settings()                 # 설정 창
    gui["tts_voice"], gui["tts_rate"], gui["tts_pitch"] = "ko-KR-SunHiNeural", "+12%", "+4Hz"
    config.save_settings(gui)
    old["notch_look"] = "aurora"                 # 앱이 자기 값 하나만 바꿔 저장
    config.save_settings(old)
    now = config.load_settings()
    assert now["tts_voice"] == "ko-KR-SunHiNeural" and now["tts_pitch"] == "+4Hz"
    assert now["notch_look"] == "aurora"
    assert old["tts_voice"] == "ko-KR-SunHiNeural"   # 앱도 새 값을 받아 둠
