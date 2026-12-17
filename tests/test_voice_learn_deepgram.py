"""고쳐 말하면 배우기, 녹음 모으기 동의, Deepgram 받아쓰기와 자동 전환."""
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import assistant as assistant_mod  # noqa: E402
import stt_deepgram  # noqa: E402
import voice_learn  # noqa: E402
from assistant import Assistant, _euro  # noqa: E402
from audio import Segment  # noqa: E402
from commands import parse  # noqa: E402
from config import load_settings  # noqa: E402

AUDIO = b"\x01\x00" * 16000  # 1초


def _clean():
    voice_learn.forget_all()
    voice_learn.delete_samples()


def _assistant(monkeypatch, **extra):
    _clean()
    monkeypatch.setattr(assistant_mod, "save_settings", lambda s: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    s["voice_samples"] = None
    s["_asked_voice_samples"] = False
    s.update(extra)
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    a.ran = []
    a.run_intent = lambda intent, text, fu: a.ran.append((intent.kind, text))
    return a


# ---------------------------------------------------------------- 고쳐 말하기
def test_correction_of_and_merge():
    assert voice_learn.correction_of("아니, 일시정지") == "일시정지"
    assert voice_learn.correction_of("아니 아니 유희왕 마스터 듀얼 열어줘") == "유희왕 마스터 듀얼 열어줘"
    assert voice_learn.correction_of("아니 됐어") is None
    assert voice_learn.correction_of("유튜브 켜줘") is None
    assert voice_learn.merge("유튜브 1시전기", "일시정지") == ("유튜브 일시정지", ("1시전기", "일시정지"))
    assert _euro("일시정지") == "로" and _euro("말귀") == "로" and _euro("마스터 듀얼") == "로" \
        and _euro("유튜브 검색") == "으로"


def test_say_no_fixes_last_and_learns(monkeypatch):
    a = _assistant(monkeypatch)
    a._last_heard = {"text": "유튜브 1시전기", "audio": AUDIO, "kind": "chat", "at": time.time()}
    a.handle_text("아니, 일시정지", follow_up=True)
    assert a.ran[-1][1] == "유튜브 일시정지"
    assert any(p["wrong"] == "1시전기" and p["right"] == "일시정지" for p in voice_learn.load())
    assert any("다음부터 '일시정지'로 알아들을게요" in t for t in a.said)
    # 녹음은 묻고 나서만 모음
    assert a.pending == {"type": "voice_samples_ok"} and voice_learn.sample_stats()[0] == 0
    a.handle_text("응", follow_up=True)
    assert a.settings["voice_samples"] is True
    n, sec = voice_learn.sample_stats()
    assert n == 1 and 0.9 < sec < 1.1
    meta = (voice_learn.samples_dir() / "metadata.csv").read_text(encoding="utf-8")
    assert "유튜브 일시정지" in meta
    # 다음부터는 같은 실수를 바로 고침
    text, _ = a._corrected("유튜브 1시전기")
    assert "일시정지" in text
    _clean()


def test_samples_not_kept_when_declined(monkeypatch):
    a = _assistant(monkeypatch)
    a._last_heard = {"text": "유튜브 1시전기", "audio": AUDIO, "kind": "chat", "at": time.time()}
    a.handle_text("아니, 일시정지", follow_up=True)
    a.handle_text("아니", follow_up=True)
    assert a.settings["voice_samples"] is False and voice_learn.sample_stats()[0] == 0
    assert voice_learn.load()  # 고친 말은 그래도 기억
    a._last_heard = {"text": "유투브 끄기", "audio": AUDIO, "kind": "chat", "at": time.time()}
    a.handle_text("아니, 유튜브 꺼줘", follow_up=True)
    assert a.pending is None and voice_learn.sample_stats()[0] == 0
    _clean()


def test_old_or_off_correction_is_ignored(monkeypatch):
    a = _assistant(monkeypatch)
    a._last_heard = {"text": "유튜브 1시전기", "audio": AUDIO, "kind": "chat", "at": time.time() - 200}
    a.handle_text("아니, 일시정지", follow_up=True)
    assert a.ran[-1][1].startswith("아니") and not voice_learn.load()
    b = _assistant(monkeypatch, voice_learn=False)
    b._last_heard = {"text": "유튜브 1시전기", "audio": AUDIO, "kind": "chat", "at": time.time()}
    b.handle_text("아니, 일시정지", follow_up=True)
    assert not voice_learn.load()


def test_quick_repeat_learns_quietly(monkeypatch):
    a = _assistant(monkeypatch)
    right = "유튜브 일시정지 해줘"
    assert parse(right).kind not in ("chat", "reminder_ask")
    a._last_heard = {"text": "유튜브 1시전기 해줘", "audio": AUDIO, "kind": "chat", "at": time.time()}
    a.handle_text(right, follow_up=True)
    assert any(p["right"] == "일시정지" for p in voice_learn.load())
    assert not any("다음부터" in t for t in a.said)
    _clean()


def test_segment_audio_reaches_last_heard(monkeypatch):
    a = _assistant(monkeypatch)
    a.awake_until = time.time() + 30
    a._turn_done_at = time.time()       # 방금 불렀거나 대답한 뒤
    seg = Segment("오늘 기분 어때", AUDIO, time.time(), time.time(), time.time())
    a.handle_segment(seg)
    assert a._last_heard and a._last_heard["audio"] == AUDIO


def test_learned_words_go_into_hints(monkeypatch):
    a = _assistant(monkeypatch)
    voice_learn.remember_pair(("유형 마스터 D", "유희왕 마스터 듀얼"))
    assert "유희왕 마스터 듀얼" in voice_learn.hint_words()
    terms = a._stt_terms()
    assert terms[0] == "클로드" and "유희왕 마스터 듀얼" in terms and "일시정지" in terms
    from stt import WhisperSTT
    assert "유희왕 마스터 듀얼" in WhisperSTT().prompt()
    _clean()


# ---------------------------------------------------------------- Deepgram
def test_listen_path_and_terms():
    terms = stt_deepgram.pick_terms(["클로드", "유희왕 마스터 듀얼", "클로드", "", "가" * 50] + ["낱말"] * 3)
    assert terms == ["클로드", "유희왕 마스터 듀얼", "낱말"]
    many = stt_deepgram.pick_terms([f"이름{i}" for i in range(200)])
    assert len(many) <= stt_deepgram.MAX_TERMS and sum(map(len, many)) <= stt_deepgram.MAX_TERM_CHARS
    p = stt_deepgram.listen_path(["유희왕 마스터 듀얼", "클로드"])
    assert p.startswith("/v1/listen?model=nova-3&language=ko&smart_format=true")
    assert p.count("keyterm=") == 2 and "%20" in p and "+" not in p and "," not in p


class FakeDG(stt_deepgram.DeepgramSTT):
    def __init__(self, replies, key="dg-secret-123", **kw):
        self._k = key
        super().__init__(lambda: self._k, lambda: ["유희왕 마스터 듀얼"], **kw)
        self.replies, self.paths = list(replies), []

    def _request(self, method, path, body, key, ctype="audio/wav", wait=None):
        self.paths.append(path)
        self.waits = getattr(self, "waits", []) + [wait]
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        status, data = r
        return status, json.dumps(data).encode()


def _ok(text):
    return 200, {"results": {"channels": [{"alternatives": [{"transcript": text}]}]}}


def test_deepgram_transcribe_and_fallback_rules(caplog):
    caplog.set_level(logging.DEBUG)
    told = []
    dg = FakeDG([_ok("유희왕 마스터 듀얼 열어줘")], on_switch=told.append)
    assert dg.transcribe(AUDIO) == "유희왕 마스터 듀얼 열어줘"
    assert "keyterm=" in dg.paths[0]
    # 크레딧 소진: 30분 쉬고 한 번만 알림
    dg.replies = [(402, {})]
    assert dg.transcribe(AUDIO) is None and not dg.usable() and told == ["credit"]
    # 틀린 키: 키를 바꿀 때까지 안 씀
    dg2 = FakeDG([(401, {})], on_switch=told.append)
    assert dg2.transcribe(AUDIO) is None and not dg2.usable() and told[-1] == "key"
    dg2._k = "new-key"
    assert dg2.usable()
    # 인터넷 문제: 한 번 늦은 걸로는 쉬지 않음 (이번 말만 PC 로), 3번 연달아면 잠시 쉼
    dg3 = FakeDG([OSError("offline"), TimeoutError(), _ok("다시 됨"), OSError("a"), OSError("b"), OSError("c")])
    assert dg3.transcribe(AUDIO) is None and dg3.usable()
    assert dg3.transcribe(AUDIO) is None and dg3.usable()
    assert dg3.transcribe(AUDIO) == "다시 됨" and dg3._net_fails == 0
    for _ in range(3):
        assert dg3.transcribe(AUDIO) is None
    assert not dg3.usable()
    # 긴 말일수록 더 기다림 (짧으면 3초, 길어도 8초)
    assert dg3._wait_for(1.0) == 3.0 and dg3._wait_for(8.0) == 4.0 and dg3._wait_for(60) == 8.0
    # keyterm 때문에 400 이면 힌트 없이 다시
    dg4 = FakeDG([(400, {}), _ok("안녕")])
    assert dg4.transcribe(AUDIO) == "안녕" and "keyterm" not in dg4.paths[1] and dg4._term_cap < 40
    # 너무 짧은 소리는 보내지 않음
    assert FakeDG([]).transcribe(b"\0\0" * 100) is None
    assert all("dg-secret-123" not in r.getMessage() for r in caplog.records)


def test_check_messages(monkeypatch):
    calls = []

    def fake(self, method, path, body, key, ctype="audio/wav"):
        calls.append(path)
        return statuses.pop(0), b"{}"
    monkeypatch.setattr(stt_deepgram.DeepgramSTT, "_request", fake)
    statuses = [200]
    assert stt_deepgram.check("k")[0] and calls[-1] == "/v1/projects"
    statuses = [401]
    ok, msg = stt_deepgram.check("k")
    assert not ok and "키가 맞지 않아요" in msg
    statuses = [403, 200]  # 프로젝트 보기 권한 없는 키 -> 짧은 무음 받아쓰기로 확인
    assert stt_deepgram.check("k")[0] and calls[-1].startswith("/v1/listen")
    assert stt_deepgram.check("")[0] is False


def test_assistant_prefers_deepgram_then_falls_back(monkeypatch):
    a = _assistant(monkeypatch, stt_engine="whisper")
    assert a.cloud is not None
    a.cloud = FakeDG([_ok("클로드 유튜브 켜줘"), (402, {})], on_switch=a._cloud_switched)

    class Local:
        ready = True

        def transcribe(self, audio):
            return "로컬 받아쓰기"
    a.stt = Local()
    seg = Segment("vosk 글자", AUDIO, time.time(), time.time(), time.time())
    assert a._transcribe(seg) == "클로드 유튜브 켜줘"
    assert a._transcribe(seg) == "로컬 받아쓰기"      # 크레딧 소진 -> PC 받아쓰기
    assert a._transcribe(seg) == "로컬 받아쓰기"      # 쉬는 동안은 Deepgram 에 묻지도 않음
    a._after_reply()
    assert any("크레딧이 다 돼서" in t for t in a.said)
    a.said.clear()
    a._after_reply()
    assert not a.said                                  # 한 번만 알림


def test_no_deepgram_without_engine_or_when_off(monkeypatch):
    assert _assistant(monkeypatch, stt_engine="vosk").cloud is None
    assert _assistant(monkeypatch, stt_engine="whisper", deepgram=False).cloud is None
    a = _assistant(monkeypatch, stt_engine="whisper")
    monkeypatch.setattr(assistant_mod, "_deepgram_key", lambda: "")
    a.cloud._key_getter = assistant_mod._deepgram_key
    assert not a.cloud.usable()   # 키가 없으면 그냥 PC 받아쓰기
