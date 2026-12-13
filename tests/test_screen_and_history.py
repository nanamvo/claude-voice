"""화면 보고 답하기, 최근 기록 기억(다시 하기·지우기)."""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import actions  # noqa: E402
import computer_agent as ca  # noqa: E402
import history  # noqa: E402
import screen_ask  # noqa: E402
import screen_control as sc  # noqa: E402
from assistant import Assistant  # noqa: E402
from commands import parse  # noqa: E402
from config import data_dir, load_settings  # noqa: E402


def setup_function(_):
    actions.performed.clear()
    history.clear()
    sc.foreground.fake_title = ""
    sc.foreground.fake_process = ""


# ---------------------------------------------------------------- 알아듣기
def test_screen_ask_detect():
    assert screen_ask.detect("이거 뭐야")["mode"] == "what"
    assert screen_ask.detect("번역해 줘")["mode"] == "translate"
    assert screen_ask.detect("이 에러 뭐야")["mode"] == "error"
    assert screen_ask.detect("화면 요약해 줘")["mode"] == "summary"
    d = screen_ask.detect("이거 영어로 번역해 줘")
    assert d["mode"] == "translate" and d["lang"] == "영어"
    assert screen_ask.detect("오늘 날씨 어때") is None
    assert screen_ask.detect("이거 저장해") is None
    assert parse("이거 뭐야").kind == "screen_ask"
    assert parse("사과를 영어로 번역해 줘").kind != "screen_ask"
    assert parse("유튜브 일시정지").kind == "media"


def test_history_parse():
    r = history.parse("아까 보던 영상 다시 틀어 줘")
    assert r and r.when == "아까" and "youtube" in r.kinds
    r = history.parse("어제 뭐 찾았지")
    assert r and r.ask and r.when == "어제" and "search" in r.kinds
    r = history.parse("아까 본 유희왕 영상 다시")
    assert r and r.words == "유희왕"
    for t in ("유튜브 일시정지", "다시 시작", "오늘 날씨 어때", "어제 본 영화 추천해 줘", "방금 뭐라고 했어"):
        assert history.parse(t) is None, t
    assert parse("그거 다시").kind == "recall"
    assert parse("기록 지워").kind == "history_forget"
    assert parse("그거 잊어").kind == "recipe_forget"


def test_history_find_time_window_and_words():
    now = datetime(2026, 12, 13, 18, 0)
    history.add("youtube", "유희왕 틀어 줘", "유희왕 마스터 듀얼", "https://www.youtube.com/watch?v=a", now=now - timedelta(hours=1))
    history.add("youtube", "롤 영상", "롤 하이라이트", "", now=now - timedelta(days=1))
    history.add("search", "날씨 검색", "날씨", "google", now=now - timedelta(minutes=5))
    got = history.find(history.parse("아까 보던 영상 다시"), now=now)
    assert got[0]["title"] == "유희왕 마스터 듀얼"
    got = history.find(history.parse("어제 본 영상 다시 틀어 줘"), now=now)
    assert got and got[0]["title"] == "롤 하이라이트"
    assert history.count() == 3
    # 같은 일을 연달아 하면 한 번만
    history.add("search", "날씨 검색", "날씨", "google", now=now)
    assert history.count() == 3
    assert history.clear() == 3 and history.count() == 0


def test_history_off_switch():
    history.add("search", "x", "x", settings={"remember_history": False})
    assert history.count() == 0


# ---------------------------------------------------------------- 비서에 연결
def _assistant(monkeypatch, routes=("claude_pro",)):
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)

    def stream(gen, **kw):
        out = " ".join(list(gen))
        if out:
            a.said.append(out)
        return out
    a.speaker.say_stream = stream
    monkeypatch.setattr(ca, "routes", lambda settings: list(routes))
    return a


def test_screen_ask_sends_only_window_and_saves_nothing(monkeypatch):
    a = _assistant(monkeypatch)
    sc.foreground.fake_title = "Traceback - VS Code"
    sc.foreground.fake_process = "Code.exe"
    seen = {}

    def fake_answer(brain, settings, routes, user, shot, state, cancel=None):
        seen.update(routes=routes, user=user, size=(shot.width, shot.height))
        state["by"] = routes[0]
        yield "모듈 이름이 틀렸다는 에러예요."
    monkeypatch.setattr(screen_ask, "answer", fake_answer)
    before = sorted(p.name for p in data_dir().rglob("*"))
    a.handle_text("이 에러 뭐야", follow_up=False)
    assert a.said[-1] == "모듈 이름이 틀렸다는 에러예요."
    assert seen["routes"] == ["claude_pro"] and "VS Code" in seen["user"]
    assert max(seen["size"]) <= screen_ask.MAX_EDGE
    after = sorted(p.name for p in data_dir().rglob("*") if p.suffix.lower() in (".jpg", ".png", ".jpeg"))
    assert not after, "화면 사진이 남으면 안 돼요"
    assert history.items()[-1]["kind"] == "screen"
    assert before is not None


def test_screen_ask_refuses_sensitive_window(monkeypatch):
    a = _assistant(monkeypatch)
    sc.foreground.fake_title = "토스 - 송금"
    called = []
    monkeypatch.setattr(screen_ask, "answer", lambda *x, **k: called.append(1) or iter(["x"]))
    a.handle_text("이거 뭐야", follow_up=False)
    assert not called and "보내지 않을게요" in a.said[-1]


def test_screen_ask_asks_before_gemini(monkeypatch):
    a = _assistant(monkeypatch, routes=("gemini",))
    a.settings["control_gemini_ok"] = None
    monkeypatch.setattr(screen_ask, "answer", lambda *x, **k: iter(["번역했어요."]))
    a.handle_text("번역해 줘", follow_up=False)
    assert a.pending and a.pending["type"] == "screen_ai_ok" and "Gemini" in a.said[-1]
    a.handle_text("응", follow_up=True)
    assert a.settings["control_gemini_ok"] is True and a.said[-1] == "번역했어요."


def test_recall_replays_last_video(monkeypatch):
    a = _assistant(monkeypatch)
    history.add("youtube", "유희왕 틀어 줘", "유희왕 마스터 듀얼", "https://www.youtube.com/watch?v=abc", {"play": True})
    actions.performed.clear()
    a.handle_text("아까 보던 영상 다시 틀어 줘", follow_up=False)
    assert ("open_url", "https://www.youtube.com/watch?v=abc") in [tuple(p[:2]) for p in actions.performed]
    assert "다시 틀었어요" in a.said[-1]


def test_recall_nothing_and_ask(monkeypatch):
    a = _assistant(monkeypatch)
    a.handle_text("아까 보던 영상 다시 틀어 줘", follow_up=False)
    assert "기록이 없어요" in a.said[-1]
    history.add("search", "마인크래프트 모드 검색", "마인크래프트 모드", "google")
    history.add("search", "날씨 검색", "날씨", "naver")
    a.handle_text("오늘 뭐 찾았지", follow_up=False)
    assert "날씨" in a.said[-1] and a.pending["type"] == "recall_pick"
    actions.performed.clear()
    a.handle_text("두 번째 다시", follow_up=True)
    assert "마인크래프트 모드 다시 검색했어요." == a.said[-1]
    assert any("google.com/search" in str(p) for p in actions.performed)


def test_forget_history_asks_first(monkeypatch):
    a = _assistant(monkeypatch)
    history.add("search", "x", "날씨", "google")
    a.handle_text("기록 지워", follow_up=False)
    assert a.pending["type"] == "history_forget" and history.count() == 1
    a.handle_text("응", follow_up=True)
    assert history.count() == 0 and "지웠어요" in a.said[-1]


def test_forget_all_memory_includes_history(monkeypatch):
    a = _assistant(monkeypatch)
    history.add("search", "x", "날씨", "google")
    a.handle_text("기억 다 지워", follow_up=False)
    assert "최근 기록 1개" in a.said[-1]
    a.handle_text("응", follow_up=True)
    assert history.count() == 0


def test_actions_are_recorded(monkeypatch):
    a = _assistant(monkeypatch)
    a.handle_text("구글에서 마인크래프트 모드 검색해 줘", follow_up=False)
    assert history.items() and history.items()[-1]["kind"] == "search"
