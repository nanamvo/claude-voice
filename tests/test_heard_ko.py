"""받아쓰기가 빨리·뭉개 말한 걸 이렇게 적어도, 바로잡은 뒤 맞는 일을 고르는지 (실제로 틀렸던 말 포함)."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from commands import parse  # noqa: E402
from correct import local_fix  # noqa: E402

DATA = Path(__file__).with_name("data_heard_ko.txt")


def _cases():
    for line in DATA.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            s, k = line.rsplit("|", 1)
            yield s, k


def test_heard_sentences_pick_right_job():
    bad = []
    for s, k in _cases():
        got = parse(local_fix(s)).kind
        if got != k:
            bad.append(f"{s!r} -> {local_fix(s)!r}: 기대 {k}, 실제 {got}")
    assert not bad, "\n".join(bad)


def test_numbers_survive_fixing():
    assert local_fix("2배석") == "2배속"
    assert parse(local_fix("2배석")).params["steps"] == 7
    assert parse(local_fix("볼륨 30으로")).params == {"dir": "set", "amount": 30}


def test_seek_direction_first():
    assert parse("앞으로 10초").params["keys"] == ["l"]
    assert parse("뒤로 30초만").params["times"] == 3


def test_mumbled_endings_fix_only_requests():
    """'켜조'·'꺼저'는 부탁으로 고치지만 '해저 터널'·'김민조' 같은 낱말은 그대로."""
    assert local_fix("크롬 켜조") == "크롬 켜줘"
    assert local_fix("유튜브 꺼저") == "유튜브 꺼줘"
    for keep in ("해저 터널", "김민조", "해조류 먹고 싶어", "엄마 조"):
        assert local_fix(keep) == keep
