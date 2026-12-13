"""받아쓰기 힌트에 설치된 게임 이름이 들어가는지."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import app_finder as af  # noqa: E402
import stt  # noqa: E402


def test_prompt_has_game_names():
    af._index = [af.Entry("Yu-Gi-Oh!  Master Duel", "steam://rungameid/1449850", "steam"),
                 af.Entry("Discord", "d", "start")]
    af._scanned_at = time.time()
    p = stt.WhisperSTT("small").prompt()
    assert p.startswith(stt.HINT)
    assert "유희왕 마스터 듀얼" in p and "디스코드" in p


def test_prompt_is_capped():
    p = stt.build_prompt(["가나다라마바사아자차"] * 100)
    assert len(p) <= len(stt.HINT) + stt.VOCAB_CHARS + 2


def test_turbo_model_id():
    assert stt.model_id("large-v3-turbo") == "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
    assert stt.model_id("small") == "small"
