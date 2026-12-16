""""잠시만요" 하고 말없이 사라지지 않기."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import actions  # noqa: E402
from assistant import Assistant  # noqa: E402
from config import load_settings  # noqa: E402


def _a():
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said, a.shown, a.hidden = [], [], 0
    a.speaker.say = lambda t: a.said.append(t)
    a.speaker.say_async = lambda t: a.said.append(t)
    a.ui.show = lambda state, **k: a.shown.append((state, k.get("reply")))

    def hide():
        a.hidden += 1
    a.ui.hide = hide
    return a


class Brain:
    available = True

    def __init__(self, action, chunks=()):
        self.action, self.chunks = action, list(chunks)

    def chat_stream(self, text, follow_up, state, context=""):
        state["action"] = self.action
        return iter(self.chunks)

    def reset(self):
        pass


def test_ignore_after_filler_shows_note_without_repeating_voice():
    a = _a()
    a.brain = Brain("ignore")

    def stream(gen, **k):
        a.speaker.filler_said = True      # '잠시만요'를 이미 말함
        return "".join(gen)
    a.speaker.say_stream = stream
    a.awake_until = time.time() + 20
    a._chat("유튜브에서 노래 틀어 줘", True)
    assert a.said == []  # 소리로 같은 안내를 되풀이하지 않음
    assert a.awake      # 한 번 흘려들어도 대화는 이어짐 (일방적으로 끊지 않음)


def test_wake_word_speech_is_never_ignored():
    a = _a()
    calls = []

    class B(Brain):
        def chat_stream(self, text, follow_up, state, context=""):
            calls.append(text)
            state["action"] = "ignore" if len(calls) == 1 else "none"
            return iter([] if len(calls) == 1 else ["네, 틀어 드릴게요."])
    a.brain = B("none")
    a.speaker.filler_said = False
    a.speaker.say_stream = lambda gen, **k: "".join(gen)
    a.awake_until = time.time() + 20
    a._chat("유튜브에서 노래 틀어 줘", False)
    assert len(calls) == 2 and "꼭 대답" in calls[1]


def test_ignore_without_filler_in_follow_up_stays_silent():
    a = _a()
    a.brain = Brain("ignore")
    a.speaker.filler_said = False
    a.speaker.say_stream = lambda gen, **k: "".join(gen)
    a.awake_until = time.time() + 20
    a._chat("엄마 나 밥 먹을게", True)
    assert a.said == [] and a.awake       # 한 번은 그냥 듣고 있음
    a._chat("응 이따 갈게", True)
    assert a.said == [] and not a.awake   # 두 번 연달아 나한테 한 말이 아니면 조용히 끝냄


def test_timeout_does_not_end_while_working():
    a = _a()
    a.awake_until = time.time() - 1
    a._working, a._work_started = True, time.time()
    a._timeout_tick()
    assert a.awake and a.hidden == 0
    a._working = False
    a.awake_until = time.time() - 1
    a._timeout_tick()
    assert not a.awake and a.hidden == 1


def test_long_work_keeps_notch_and_tells_status():
    a = _a()
    a._working, a._work_started, a._work_warned = True, time.time() - 25, 0
    a.speaker.last_spoke_end = 0.0
    a._work_watch(time.time())
    assert ("thinking", "아직 하는 중이에요") in a.shown
    assert any("아직 하는 중이에요" in s for s in a.said)
    n = len(a.said)
    a._work_watch(time.time())               # 한 번만 말함
    assert len(a.said) == n


def test_empty_answer_to_search_opens_browser(monkeypatch):
    a = _a()
    opened = []
    monkeypatch.setattr(actions, "web_search", lambda q, e="google": opened.append(q))
    a.brain = Brain("none")
    a.speaker.say_stream = lambda gen, **k: ""
    a._chat("오늘 환율 검색해 줘", False)
    assert opened and any("검색 결과를 브라우저" in s for s in a.said)


def test_worker_error_says_reason():
    a = _a()

    def boom(seg):
        raise RuntimeError("x")
    a.handle_segment = boom
    a._q.put(object())
    import threading
    th = threading.Thread(target=a._worker, daemon=True)
    th.start()
    time.sleep(0.8)
    a._stop.set()
    th.join(2)
    assert any("문제가 생겨서 못 했어요" in s for s in a.said) and a._working is False
