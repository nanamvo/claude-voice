"""유튜브 일시정지 같은 재생 조작을 검색보다 먼저, 받아쓰기 실수가 있어도 알아듣는지."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import actions  # noqa: E402
from assistant import Assistant  # noqa: E402
from commands import parse  # noqa: E402
from config import load_settings  # noqa: E402

PAUSE = [
    "유튜브 1시정지에 따라 1시정지",     # 실제로 받아쓴 글 (2026-12-13)
    "유튜브 작감이 일수장시 해줘",       # 실제로 검색창에 들어간 글 (잠깐 일시정지 해줘)
    "작감이 일수장시 해줘",
    "유튜브 일시정지해줘", "유튜브 일시 중지", "일시중지 해 줘", "잠깐 멈춰", "멈춰", "정지해 줘",
    "유튜브 다시 재생해줘", "영상 다시 틀어줘", "유튜브 1시 정지",
]


def test_pause_phrases_are_media():
    for t in PAUSE:
        i = parse(t)
        assert (i.kind, i.params.get("cmd")) == ("media", "play_pause"), (t, i)


def test_next_prev_mute():
    assert parse("유튜브 다음 영상").params == {"cmd": "next"}
    assert parse("이전 영상 틀어줘").params == {"cmd": "prev"}
    assert parse("음소거 해줘").params == {"dir": "mute_on"}


def test_search_still_works():
    assert parse("유튜브에서 로파이 음악 틀어줘").params == {"query": "로파이 음악", "play": True}
    assert parse("유튜브 아이유").params["query"] == "아이유"
    assert parse("유튜브 일시정지 하는 법 찾아줘").kind == "youtube"
    assert parse("유튜브 로파이 틀어줘").params["query"] == "로파이"   # '로'를 조사로 잘라 먹지 않음


def _make():
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    actions.performed.clear()
    return a


def test_pause_presses_media_key_not_search():
    a = _make()
    for t in ("유튜브 1시정지에 따라 1시정지", "유튜브 작감이 일수장시 해줘"):
        actions.performed.clear()
        a.handle_text(t, follow_up=False)
        assert not any(p[0] in ("open_url", "youtube") for p in actions.performed), actions.performed
        assert any("media_play_pause" in str(p) for p in actions.performed), actions.performed


def test_vague_youtube_asks_first():
    a = _make()
    a.handle_text("유튜브 로파이 해줘", follow_up=False)
    assert a.pending == {"type": "youtube_ask", "query": "로파이"}
    assert not any(p[0] == "open_url" for p in actions.performed)
    a.handle_text("응", follow_up=True)
    assert any("search_query=%EB%A1%9C%ED%8C%8C%EC%9D%B4" in str(p) for p in actions.performed)
