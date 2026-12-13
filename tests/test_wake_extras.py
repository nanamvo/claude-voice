"""박수 두 번으로 부르기, Whisper 가 지어낸 문장 거르기."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
sys.path.insert(0, str(ROOT / "app"))

from audio import ClapDetector  # noqa: E402
from stt import looks_made_up  # noqa: E402

B = 0.05  # 한 칸 = 0.05초


def run(levels, noise=300.0):
    d, fired = ClapDetector(), []
    for i, r in enumerate(levels):
        if d.feed(r, noise, i * B):
            fired.append(i)
    return fired


def test_double_clap_wakes():
    quiet = [300] * 10
    clap = [8000, 900]
    assert run(quiet + clap + [300] * 5 + clap + quiet)  # 0.35초 간격


def test_single_clap_does_not_wake():
    assert not run([300] * 10 + [8000, 900] + [300] * 40)


def test_speech_and_music_do_not_wake():
    talk = [300] * 5 + [6000, 7000, 6500, 7200, 6800, 5000] + [300] * 3
    assert not run(talk * 4)
    assert not run([300] * 5 + [9000] * 30)


def test_claps_too_far_apart_do_not_wake():
    assert not run([300] * 10 + [8000, 900] + [300] * 30 + [8000, 900] + [300] * 5)


def test_cooldown_stops_repeat():
    clap = [8000, 900]
    one = [300] * 6 + clap + [300] * 5 + clap
    assert len(run(one + one)) == 1


def test_made_up_phrases_dropped():
    assert looks_made_up("시청해주셔서 감사합니다")
    assert looks_made_up("한글자막 by 한효정")
    assert looks_made_up("네 네 네 네 네 네 네 네")
    assert looks_made_up("유튜브 켜줘", [(0.8, -1.0, 1.1)])      # 말소리 아님 + 자신 없음
    assert looks_made_up("아아아", [(0.1, -0.3, 3.1)])          # 반복으로 부풀림


def test_real_commands_kept():
    assert not looks_made_up("클로드 유튜브 일시정지해 줘", [(0.05, -0.25, 1.2)])
    assert not looks_made_up("유희왕 마스터 듀얼 열어줘")
    assert not looks_made_up("네 그래 보내줘")


def test_clap_setting_saved_by_settings_window():
    src = (ROOT / "app" / "settings_gui.py").read_text(encoding="utf-8")
    assert 's["clap_wake"]' in src
    a = (ROOT / "app" / "assistant.py").read_text(encoding="utf-8")
    assert 'settings.get("clap_wake")' in a


def test_low_thud_is_not_a_clap():
    d, fired = ClapDetector(), False
    seq = [300] * 6 + [8000, 900] + [300] * 5 + [8000, 900] + [300] * 5
    for i, r in enumerate(seq):
        fired |= d.feed(r, 300.0, i * B, bright=0.1)  # 낮은 '쿵' 소리
    assert not fired


def test_high_ratio_tells_bright_from_dull():
    import numpy as np
    from audio import high_ratio
    t = np.arange(800) / 16000
    assert high_ratio(np.sin(2 * np.pi * 3000 * t)) > 0.9
    assert high_ratio(np.sin(2 * np.pi * 150 * t)) < 0.1


def test_tapping_notch_stops_talking():
    o = (ROOT / "app" / "overlay.py").read_text(encoding="utf-8")
    m = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "self.on_tap()" in o and 'on_gesture("stop")' in m
