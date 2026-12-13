"""실제로 말할 법한 한국어 명령 묶음: 규칙이 어떤 일로 고르는지 (못 알아듣던 말이 다시 나빠지지 않게)."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from commands import parse  # noqa: E402

DATA = Path(__file__).with_name("data_commands_ko.txt")


def _cases():
    for line in DATA.read_text(encoding="utf-8").splitlines():
        if line.strip():
            s, k = line.rsplit("|", 1)
            yield s, k


def test_korean_command_set():
    bad = [(s, k, parse(s).kind) for s, k in _cases() if parse(s).kind != k]
    assert not bad, "\n".join(f"{s!r}: 기대 {k}, 실제 {got}" for s, k, got in bad)


def test_close_keeps_target_name():
    assert parse("유튜브 좀 꺼줘").params == {"name": "유튜브"}
    assert parse("카톡 창으로 바꿔줘").params == {"name": "카톡"}
    assert parse("안녕하세요 라고 써줘").params == {"text": "안녕하세요"}
