"""짧은 대답·한두 낱말 명령이 끝점 판단에서 버려지거나 앞뒤 말과 붙지 않게,
'그거 꺼'·'아까 그 창 위로'처럼 앞 차례를 가리키는 말이 방금 대상을 찾게, 붙어 들린 짧은 명령 나누기."""
import json
import os
import sys
import tempfile
import time
import types
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import assistant as assistant_mod  # noqa: E402
import audio  # noqa: E402
import refers  # noqa: E402
from assistant import Assistant  # noqa: E402
from commands import Intent, parse  # noqa: E402
from config import load_settings  # noqa: E402

LOUD = (np.ones(800, dtype=np.int16) * 3000).tobytes()
LOUD_HEARD = b""
QUIET = np.zeros(800, dtype=np.int16).tobytes()


def _run(blocks, want_all, vosk_hears=True, end_silence=0.8):
    """vosk_hears=False: Vosk 가 짧은 '응'을 글자로 못 잡는 경우."""
    clock = {"t": 1000.0}
    fake_time = types.SimpleNamespace(time=lambda: clock["t"], sleep=lambda s: None)
    got = []
    listener = audio.Listener("x", on_segment=lambda seg: got.append(seg), end_silence=end_silence,
                              want_all=lambda: want_all)

    class Rec:
        def __init__(self, *a):
            self.pending = ""

        def SetWords(self, v):
            pass

        def AcceptWaveform(self, data):
            clock["t"] += 0.05
            if vosk_hears == "late":
                if data == LOUD_HEARD:
                    self.pending = "말해"
            elif data == LOUD and vosk_hears:
                self.pending = "말해"
            return False

        def Result(self):
            return json.dumps({"text": ""})

        def PartialResult(self):
            return json.dumps({"partial": self.pending})

        def FinalResult(self):
            return json.dumps({"text": self.pending})

    class Stream:
        def __init__(self, callback=None, **kw):
            for b in blocks:
                callback(b, 800, None, None)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            listener.stop()
            return False

    vosk = types.SimpleNamespace(KaldiRecognizer=Rec, Model=lambda p: None, SetLogLevel=lambda v: None)
    sd = types.SimpleNamespace(RawInputStream=Stream)
    old = {k: sys.modules.get(k) for k in ("vosk", "sounddevice")}
    sys.modules["vosk"], sys.modules["sounddevice"] = vosk, sd
    old_time = audio.time
    audio.time = fake_time
    real_get = listener._q.get

    def get(timeout=None):
        if listener._q.empty():
            listener.stop()
            raise audio.queue.Empty
        return real_get(timeout=timeout)

    listener._q.get = get
    try:
        listener.run()
    finally:
        audio.time = old_time
        for k, v in old.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    return got


def test_short_answer_reaches_stt_while_listening():
    # '응' 0.2초 — Vosk 는 글자를 못 잡았지만 대화 중이면 정확한 받아쓰기로 넘김
    got = _run([QUIET] * 4 + [LOUD] * 4 + [QUIET] * 24, want_all=True, vosk_hears=False)
    assert len(got) == 1 and got[0].audio


def test_short_noise_ignored_when_asleep_and_not_glued():
    # 잠든 동안 짧은 소리(글자 없음) 뒤 2초 쉬고 진짜 말 -> 그 말만, 앞 소리는 붙지 않음
    blocks = [LOUD] * 4 + [QUIET] * 40 + [LOUD] * 10 + [QUIET] * 24
    got = _run(blocks, want_all=False, vosk_hears=False)
    assert got == []                                  # 글자도 호출어도 없으니 아무것도 안 넘김
    # Vosk 가 뒤 말만 알아듣는 경우: 앞 짧은 소리 오디오가 그 말 앞에 붙지 않음
    calls = {"n": 0}
    got2 = _run_late(blocks)
    assert len(got2) == 1 and len(got2[0].audio) < 40 * 1600


def _run_late(blocks):
    """앞 4조각은 Vosk 가 못 알아듣고, 뒤 말만 '말'로 알아듣는 경우."""
    seen = {"n": 0}
    orig = np.frombuffer(LOUD, dtype=np.int16)
    louder = (orig.astype(np.int32) + 1).astype(np.int16).tobytes()
    late = [louder if i >= 44 and b == LOUD else b for i, b in enumerate(blocks)]
    global LOUD_HEARD
    LOUD_HEARD = louder
    return _run(late, want_all=False, vosk_hears="late")


def test_short_command_with_text_still_passes():
    got = _run([LOUD] * 4 + [QUIET] * 24, want_all=True, vosk_hears=True)
    assert [s.text for s in got] == ["말해"]


def test_long_pause_inside_still_one_sentence():
    # 0.6초 쉼은 여전히 한 문장
    got = _run([LOUD] * 10 + [QUIET] * 12 + [LOUD] * 10 + [QUIET] * 24, want_all=True, vosk_hears=True)
    assert len(got) == 1


# ---------------------------------------------------------------- 앞 차례를 가리키는 말
LAST = {"name": "유튜브", "at": 0.0}


def _last(age=10):
    return {"name": "유튜브", "at": time.time() - age}


@pytest.mark.parametrize("said,kind,op", [
    ("그거 꺼", "close_app", None), ("그 창 꺼", "close_app", None), ("아까 그 창 위로", "switch_window", None),
    ("방금 그 창 앞으로", "switch_window", None), ("그거 위로 올려", "switch_window", None), ("그거 위로", "switch_window", None),
    ("그 창 크게", "window", "max"), ("그거 크게 해 줘", "window", "max"), ("그거 내려줘", "window", "min"),
    ("아까 그 창 내려", "window", "min"), ("그 앱 닫아", "close_app", None), ("꺼", "close_app", None)])
def test_reference_goes_to_last_target(said, kind, op):
    r = refers.resolve(said, parse(said), _last())
    assert r is not None and r.kind == kind and r.params["name"] == "유튜브", (said, parse(said), r)
    if op:
        assert r.params["op"] == op


@pytest.mark.parametrize("said", ["소리 크게", "유튜브 꺼", "크롬 창 위로", "오늘 날씨", "그거 뭐야", "그거 재밌다",
                                  "그거 어떻게 해", "메모장 켜"])
def test_not_a_reference(said):
    assert refers.resolve(said, parse(said), _last()) is None, said


def test_bare_off_only_right_after():
    assert refers.resolve("꺼", parse("꺼"), _last(age=600)) is None          # 한참 뒤 '꺼'만은 모름 -> AI
    assert refers.resolve("그거 꺼", parse("그거 꺼"), _last(age=600)) is not None
    assert refers.resolve("그거 꺼", parse("그거 꺼"), _last(age=3600)) is None   # 너무 오래 전
    assert refers.resolve("그거 꺼", parse("그거 꺼"), None) is None


def test_ref_only_names():
    for n in ["아까 그", "방금 그", "그", "그거", "아까 그 창"]:
        assert refers.ref_only(n), n
    for n in ["유튜브", "크롬", "윤가놈", ""]:
        assert not refers.ref_only(n), n


# ---------------------------------------------------------------- 붙어 들린 짧은 명령
def test_split_and_collapse():
    seq = refers.split_short("멈춰 다음", parse)
    assert [i.params.get("cmd") for i in seq] == ["play_pause", "next"]
    assert [i.params.get("cmd") for i in refers.split_short("다음 다음", parse)] == ["next", "next"]
    assert len(refers.split_short("멈춰 멈춰", parse)) == 1
    assert refers.split_short("유튜브 틀어줘", parse) == [] and refers.split_short("오늘 날씨 어때", parse) == []
    assert refers.collapse("꺼 꺼") == "꺼" and refers.collapse("닫아 닫아") == "닫아"
    assert refers.collapse("유튜브 꺼") == "유튜브 꺼"


# ---------------------------------------------------------------- 비서에서 여러 차례 이어서
def _assistant(monkeypatch):
    monkeypatch.setattr(assistant_mod, "save_settings", lambda s: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    s["intent_ai"] = False
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    a.ran = []
    real = a.run_intent

    def run(intent, text, fu):
        a.ran.append(intent)
        a._note_target(intent.kind, intent.params)
    a.run_intent = run
    a._real_run = real
    return a


def test_multi_turn_reference(monkeypatch):
    a = _assistant(monkeypatch)
    a._dispatch("크롬 창 위로", parse("크롬 창 위로"), True)
    a._dispatch("메모장 켜", parse("메모장 켜"), True)
    a._dispatch("그거 내려줘", parse("그거 내려줘"), True)
    assert a.ran[-1].kind == "window" and a.ran[-1].params == {"op": "min", "name": "메모장"}
    a._dispatch("아까 그 창 위로", parse("아까 그 창 위로"), True)
    assert a.ran[-1].kind == "switch_window" and a.ran[-1].params["name"] == "메모장"


def test_closed_target_not_referenced_again(monkeypatch):
    a = _assistant(monkeypatch)
    a._dispatch("메모장 켜", parse("메모장 켜"), True)
    a._dispatch("메모장 꺼", parse("메모장 꺼"), True)
    assert a._last_target is None
    a.ran.clear()
    a._dispatch("그거 위로", parse("그거 위로"), True)
    assert not a.ran or a.ran[-1].kind == "chat"


def test_glued_short_commands_run_in_order(monkeypatch):
    a = _assistant(monkeypatch)
    a._dispatch("멈춰 다음", parse("멈춰 다음"), True)
    assert [i.params.get("cmd") for i in a.ran] == ["play_pause", "next"]
    a.ran.clear()
    a._note_target("youtube", {"query": "유희왕"})
    a._dispatch("꺼 꺼", parse("꺼 꺼"), True)
    assert len(a.ran) == 1 and a.ran[0].kind == "close_app" and a.ran[0].params["name"] == "유튜브"


def test_run_intent_notes_target():
    import inspect
    assert "_note_target" in inspect.getsource(Assistant.run_intent)
