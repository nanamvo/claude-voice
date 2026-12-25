"""잘린 이름 복구를 열린 창 이름으로 넓힘 + 창이 없던 명령을 바로 다시 말하면 배움 (.135).

오류 종류 1 (.133 이어서): 고정 목록에 없는 앱('스코드 꺼', '브시디언 열어', '그마 켜')은 첫 음절이 잘리면
못 찾음 -> 지금 열린 창의 프로그램·사이트 이름과 등록한 앱 이름으로도 고침 (창 제목은 안 씀, PC 밖으로 안 나감).
오류 종류 2: '그롬 꺼'처럼 닫을 창이 없는 명령 뒤에 바로 '크롬 꺼'라고 다시 말해도 배우지 않았음 -> 이제 배움."""
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import commands  # noqa: E402
import live_vocab  # noqa: E402
from commands import parse  # noqa: E402


@pytest.fixture
def live():
    commands.set_live_names(["오브시디언", "피그마", "슬랙", "반디집", "구글 문서", "Obsidian"])
    yield
    commands.set_live_names([])


@pytest.mark.parametrize("s,name", [("브시디언 열어", "오브시디언"), ("그마 켜", "피그마"), ("디집 열어", "반디집")])
def test_live_names_repair(live, s, name):
    assert parse(s).params.get("name") == name, s


def test_live_short_name_needs_two_left(live):
    assert parse("랙 꺼").params.get("name") == "랙"          # 열린 창 이름은 한 음절만 남으면 고치지 않음


def test_live_names_skip_spaces_and_dupes(live):
    assert "구글 문서" not in commands.LIVE_CLIP_NAMES
    assert len(commands.LIVE_CLIP_NAMES) == len(set(commands.LIVE_CLIP_NAMES))


def test_without_live_names_nothing_changes():
    commands.set_live_names([])
    assert parse("브시디언 열어").params.get("name") == "브시디언"


def test_fixed_names_still_work(live):
    assert parse("롬 꺼").params.get("name") == "크롬"
    assert parse("튜브 꺼").params.get("name") == "유튜브"


# ---------------------------------------------------------------- 바로 다시 말해서 고친 것 배우기
from test_flow import make  # noqa: E402


def test_learn_after_missing_window(monkeypatch):
    import voice_learn
    a = make()
    monkeypatch.setattr(a, "_find_close_targets", lambda nm: [] if nm == "그롬" else ["win"])
    monkeypatch.setattr(a, "_is_yt_name", lambda nm: False)
    import actions
    monkeypatch.setattr(actions, "find_app", lambda nm, apps=None: None)
    learned = []
    monkeypatch.setattr(voice_learn, "learn", lambda wrong, right: learned.append((wrong, right)) or (wrong, right))
    monkeypatch.setattr(a, "_teach_if_name", lambda n: None)
    first = parse("그롬 꺼")
    assert a._heard_kind(first) == "window_missing"
    a._last_heard = {"text": "그롬 꺼", "audio": None, "kind": a._heard_kind(first), "at": time.time()}
    a._learn_repeat("크롬 꺼", "크롬 꺼", parse("크롬 꺼"))
    assert learned == [("그롬 꺼", "크롬 꺼")]


def test_no_learn_when_window_existed(monkeypatch):
    import voice_learn
    a = make()
    monkeypatch.setattr(a, "_find_close_targets", lambda nm: ["win"])
    learned = []
    monkeypatch.setattr(voice_learn, "learn", lambda w, r: learned.append((w, r)))
    first = parse("크롬 꺼")
    a._last_heard = {"text": "크롬 꺼", "audio": None, "kind": a._heard_kind(first), "at": time.time()}
    a._learn_repeat("엣지 꺼", "엣지 꺼", parse("엣지 꺼"))
    assert learned == []


def test_refresh_clip_names_uses_program_names_only(monkeypatch):
    import winctl
    a = make()
    a._clip_at = 0.0
    monkeypatch.setattr(winctl, "describe_all", lambda limit=15: ["오브시디언", "피그마"])
    a.settings["apps"] = [{"name": "반디집"}]
    a._refresh_clip_names()
    assert set(commands.LIVE_CLIP_NAMES) >= {"오브시디언", "피그마", "반디집"}
    commands.set_live_names([])


def test_real_1216_again():
    assert parse("잘못 틀어진 것만 닫아줘").kind == "close_recent"
    i = parse("유튜브 앱 틀어줘")
    assert i.kind == "switch_window" and i.params["name"] == "유튜브"
    assert live_vocab.snap("윤관홍", ["윤가놈"])["name"] == "윤가놈"
