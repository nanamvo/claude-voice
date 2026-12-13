"""Whisper 가 지어낸 문장 거르기, 노치 눌러 멈추기, 박수 호출은 없음."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
sys.path.insert(0, str(ROOT / "app"))

from stt import looks_made_up  # noqa: E402

B = 0.05  # 한 칸 = 0.05초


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


def test_tapping_notch_stops_talking():
    o = (ROOT / "app" / "overlay.py").read_text(encoding="utf-8")
    m = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "self.on_tap()" in o and 'on_gesture("stop")' in m



def test_no_clap_wake():
    for f in ("audio.py", "assistant.py", "settings_gui.py"):
        src = (ROOT / "app" / f).read_text(encoding="utf-8")
        assert "on_clap" not in src and "ClapDetector" not in src and "박수 두 번" not in src
