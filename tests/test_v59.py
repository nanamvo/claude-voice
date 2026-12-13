"""v.59: 늦은 AI 답 버리지 않기, 자동 음량 맞춤, 유튜브 앱 바로가기, 목소리 파일 확인."""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import actions  # noqa: E402
import audio  # noqa: E402
import fallback_ai as fb  # noqa: E402
import intent_ai  # noqa: E402
import tts  # noqa: E402


def test_far_voice_gets_boosted_but_noise_does_not():
    g = audio.AutoGain(0.6)
    noise = 120.0
    assert not g.voiced(200, noise)          # 잡음 수준은 말이 아님
    assert g.voiced(400, noise)               # 멀리서 작게 말한 소리 (예전 기준 300 넘어도 잡음×2.5=300 근처)
    for _ in range(40):
        gain = g.update(700, True)
    assert 3.0 < gain <= g.max_gain
    near = audio.AutoGain(0.6)
    for _ in range(40):
        gn = near.update(5000, True)
    assert gn < 1.25                           # 가까이서 크게 말하면 그대로
    x = (np.ones(800, dtype=np.int16) * 700).tobytes()
    y = np.frombuffer(audio.AutoGain.apply(x, gain), dtype=np.int16)
    assert y.max() > 2000


def test_segment_normalize():
    quiet = (np.sin(np.linspace(0, 200, 16000)) * 1500).astype(np.int16).tobytes()
    out = np.frombuffer(audio.normalize_segment(quiet), dtype=np.int16)
    assert np.abs(out).max() > 10000
    silent = np.zeros(16000, dtype=np.int16).tobytes()
    assert audio.normalize_segment(silent) == silent


def test_other_ai_answer_used_when_claude_fails(monkeypatch):
    monkeypatch.setattr(fb, "order", lambda s: [fb.PROVIDERS["gemini"]])
    monkeypatch.setattr(intent_ai, "_claude_provider", lambda s: object())

    def bad_claude(*a, **k):
        raise RuntimeError("끊김")
    monkeypatch.setattr(intent_ai, "_call_claude", bad_claude)
    monkeypatch.setattr(intent_ai, "_call", lambda *a, **k: {"x": 1})
    monkeypatch.setattr(intent_ai, "_calls", lambda obj: [("youtube", {"query": "노래", "play": True})])
    t0 = time.time()
    assert intent_ai.ask("유튜브에서 노래 틀어줘", {}, timeout=2.5) == [("youtube", {"query": "노래", "play": True})]
    assert time.time() - t0 < 1.0               # Claude 가 실패하면 기다리지 않음


def test_late_claude_answer_is_kept(monkeypatch):
    monkeypatch.setattr(fb, "order", lambda s: [])
    monkeypatch.setattr(intent_ai, "_claude_provider", lambda s: object())

    def slow(*a, **k):
        time.sleep(0.8)
        return [("close_app", {"name": "크롬"}), ("youtube", {"query": "악역영애", "play": True})]
    monkeypatch.setattr(intent_ai, "_call_claude", slow)
    monkeypatch.setattr(intent_ai, "SPEED", intent_ai._Speed())
    got = intent_ai.ask("크롬 창은 닫고 유튜브 앱에서 틀어달라고", {}, timeout=0.5)
    assert got and got[0][0] == "close_app"


def test_youtube_app_shortcut_parsing():
    cmd = actions.parse_app_shortcut(r"C:\Program Files\Google\Chrome\Application\chrome_proxy.exe",
                                     '--profile-directory="Profile 1" --app-id=agimnkijcaahngcdmfeangaknmldooml')
    assert cmd[1:] == ["--profile-directory=Profile 1", "--app-id=agimnkijcaahngcdmfeangaknmldooml"]
    assert actions.parse_app_shortcut(r"C:\x\chrome.exe", "--new-window") is None
    assert actions.parse_app_shortcut(r"C:\x\evil.exe", "--app-id=agimnkijcaahngcdmfeangaknmldooml") is None


def test_bad_cached_voice_file_is_rebuilt(tmp_path):
    good = tmp_path / "a.mp3"
    good.write_bytes(b"\xff\xf3\x64\xc4" + b"0" * 100)
    bad = tmp_path / "b.mp3"
    bad.write_bytes(b"RIFF" + b"0" * 100)
    assert tts.Speaker._is_mp3(good) and not tts.Speaker._is_mp3(bad)
