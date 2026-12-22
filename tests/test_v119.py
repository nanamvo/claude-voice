"""비서 자기 목소리 되들림(문장 끝부분만 다시 들려도), 말한 뒤 지난 소리가 다음 말 앞에 붙는 것,
앱 찾기 단계(지정 이름이 딱 맞을 때만 먼저, 비슷하기만 하면 시작 메뉴의 정확한 이름 먼저)."""
import json
import os
import sys
import tempfile
import types
from pathlib import Path

import numpy as np

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import actions  # noqa: E402
import assistant as assistant_mod  # noqa: E402
import audio  # noqa: E402
from assistant import Assistant, _echo_like  # noqa: E402
from config import load_settings  # noqa: E402

REPLY = "오늘 서울은 맑고 낮 기온은 12도예요. 저녁에는 비 소식이 있어서 우산을 챙기시면 좋아요."


def _flat(s):
    from text_utils import normalize
    return normalize(s).replace(" ", "")


def test_echo_of_reply_tail_caught():
    m = _flat(REPLY)
    for heard in ["저녁엔 비 소식이 있어서 우산을", "우산을 챙기시면 좋아요", "낮 기온은 12도에요"]:
        assert _echo_like(_flat(heard), m), heard


def test_user_command_not_echo():
    m = _flat(REPLY)
    for heard in ["볼륨 줄여", "유튜브 꺼줘", "내일 날씨는 어때", "우산 어디 있어"]:
        assert not _echo_like(_flat(heard), m), heard


def test_assistant_is_echo_uses_whole_reply(monkeypatch):
    monkeypatch.setattr(assistant_mod, "save_settings", lambda s: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a._last_reply = REPLY
    a.speaker.current = ""
    assert a._is_echo("저녁엔 비 소식이 있어서 우산을 챙기시면")
    assert not a._is_echo("우산 어디 뒀더라")


# ---------------------------------------------------------------- 말한 뒤 지난 소리가 앞에 붙지 않게
LOUD = (np.ones(800, dtype=np.int16) * 3000).tobytes()
QUIET = np.zeros(800, dtype=np.int16).tobytes()


def _run(blocks, muted_at):
    clock = {"t": 1000.0, "i": 0}
    fake_time = types.SimpleNamespace(time=lambda: clock["t"], sleep=lambda s: None)
    got = []
    listener = audio.Listener("x", on_segment=lambda seg: got.append(seg), end_silence=0.8,
                              want_all=lambda: True, is_muted=lambda: clock["i"] in muted_at)

    class Rec:
        def __init__(self, *a):
            self.pending = ""

        def SetWords(self, v):
            pass

        def AcceptWaveform(self, data):
            clock["t"] += 0.05
            clock["i"] += 1
            if data == LOUD:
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
        b = real_get(timeout=timeout)
        return b

    listener._q.get = get
    # 말하는 동안(muted)은 AcceptWaveform 이 안 불리므로 블록 번호를 따로 셈
    orig_muted = listener.is_muted
    count = {"n": 0}

    def muted():
        return count["n"] in muted_at
    listener.is_muted = muted
    real_get2 = listener._q.get

    def get2(timeout=None):
        b = real_get2(timeout=timeout)
        count["n"] += 1
        return b
    listener._q.get = get2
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


def test_pre_roll_is_fresh_after_speaking():
    # 조용(10) -> 비서가 말함(20, 마이크 무시) -> 바로 사람 말(10) -> 쉼
    blocks = [QUIET] * 10 + [QUIET] * 20 + [QUIET] * 2 + [LOUD] * 10 + [QUIET] * 24
    muted = set(range(11, 31))
    got = _run(blocks, muted)
    assert len(got) == 1
    # 말 앞에 붙는 건 말이 끝난 뒤의 '지금' 소리 2조각뿐 (예전엔 말하기 전 0.4초가 붙었음)
    n = len(got[0].audio) // 1600
    full = len(_run([QUIET] * 40 + [LOUD] * 10 + [QUIET] * 24, set())[0].audio) // 1600
    assert n == full - (audio.PRE_ROLL - 2), (n, full)


# ---------------------------------------------------------------- 앱 찾기 단계
INDEX = [("메모장", "notepad.exe"), ("카카오톡", "kakao.exe")]


def test_exact_alias_first():
    apps = [{"name": "메모장", "target": "mine.exe"}]
    assert actions.find_app("메모장", apps, INDEX) == ("메모장", "mine.exe")


def test_similar_alias_does_not_steal_exact_shortcut():
    # 예전엔 비슷한 '메모장2'(0.88)가 시작 메뉴의 정확한 '메모장'을 가로챘음
    apps = [{"name": "메모장2", "target": "other.exe"}]
    assert actions.find_app("메모장", apps, INDEX) == ("메모장", "notepad.exe")


def test_similar_alias_used_when_no_exact_shortcut():
    apps = [{"name": "메모장2", "target": "other.exe"}]
    assert actions.find_app("메모장", apps, [("계산기", "calc.exe")]) == ("메모장2", "other.exe")
