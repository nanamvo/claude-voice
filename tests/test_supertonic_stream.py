"""Supertonic(PC 안 목소리)과 첫 마디 빨리 말하기."""
import os
import sys
import tempfile
import types
import wave
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import numpy as np  # noqa: E402

import aec  # noqa: E402
import supertonic_tts as st  # noqa: E402
import voices  # noqa: E402
from brain import _tagged_sentences, split_sentences  # noqa: E402
from tts import Speaker  # noqa: E402


class FakeEngine:
    sample_rate = 44100

    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def get_voice_style(self, voice_name):
        return f"style-{voice_name}"

    def synthesize(self, text, voice_style, total_steps, speed, silence_duration, lang):
        if self.fail:
            raise RuntimeError("boom")
        self.calls.append((text, voice_style, total_steps, speed, lang))
        return np.sin(np.linspace(0, 200, 4410, dtype=np.float32)).reshape(1, -1) * 0.5, np.array([0.1])


def test_supertonic_voice_makes_wav_in_pc():
    eng = FakeEngine()
    sp = Speaker("supertonic:M2", "+20%", 0.6)
    sp.supertonic_engine = eng
    p = sp._synth("안녕하세요.")
    assert p and p.suffix == ".wav"
    with wave.open(str(p)) as w:
        assert w.getframerate() == 44100 and w.getnframes() == 4410
    text, style, steps, speed, lang = eng.calls[0]
    assert style == "style-M2" and lang == "ko" and speed == 1.2 and steps == st.STEPS
    assert sp._synth("안녕하세요.") == p and len(eng.calls) == 1   # 두 번째는 저장해 둔 것


def test_not_ready_falls_back_to_current_voice(monkeypatch):
    used = []

    class FakeComm:
        def __init__(self, text, voice, rate, pitch):
            used.append(voice)

        async def save(self, path):
            Path(path).write_bytes(b"ID3fake")
    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=FakeComm))
    monkeypatch.setattr(st, "ready", lambda: False)
    sp = Speaker("supertonic:F1", "+10%", 0.6)
    p = sp._synth("아직 준비 안 됐어요.")
    assert p and p.suffix == ".mp3" and used == ["ko-KR-SunHiNeural"]


def test_engine_error_falls_back_and_leaves_no_file(monkeypatch):
    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(
        Communicate=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline"))))
    sp = Speaker("supertonic:F3", "+0%", 0.6)
    sp.supertonic_engine = FakeEngine(fail=True)
    assert sp._synth("실패해요.") is None   # 그러면 윈도우 목소리로
    assert not list(sp.cache.glob(f"{sp._cache_file('실패해요.').stem}*"))


def test_notifications_use_pc_voice_and_are_not_kept(monkeypatch):
    played = []
    sp = Speaker("ko-KR-SunHiNeural", "+10%", 0.6)
    sp.supertonic_engine = FakeEngine()
    monkeypatch.setattr(sp, "_play_mp3", lambda path: played.append(Path(path).exists()))
    monkeypatch.setattr(sp, "_sapi_env", lambda t: played.append("sapi"))
    sp.say_local("민지: 내일 회의 3시예요")
    assert played == [True]
    assert not list(sp.cache.glob("notify_*.wav"))   # 남이 쓴 글은 남기지 않음


def test_ensure_ready_skipped_in_tests_and_when_off():
    called = []
    assert st.ensure_ready({"supertonic": False}, lambda: called.append(1)) is False
    assert st.ensure_ready({}, lambda: called.append(1)) is False
    assert called == []


def test_only_official_pinned_package_and_env_cleared(monkeypatch):
    assert st.PKGS == ["supertonic==1.3.1"]
    monkeypatch.setenv("SUPERTONIC_MODEL_REPO", "someone/else")
    monkeypatch.setenv("SUPERTONIC_MODEL_REVISION", "abc")
    st._clean_env()
    assert "SUPERTONIC_MODEL_REPO" not in os.environ and "SUPERTONIC_MODEL_REVISION" not in os.environ


def test_pip_install_runs_one_at_a_time(monkeypatch):
    seen = []

    def fake_run(cmd, **k):
        assert aec._pip_lock.locked()
        seen.append(cmd)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(aec.subprocess, "run", fake_run)
    ok, _ = aec.pip_install(["supertonic==1.3.1"], check=lambda: True)
    assert ok and seen[0][-1] == "supertonic==1.3.1" and seen[0][1:4] == ["-m", "pip", "install"]


def test_speed_mapping_and_status():
    assert st.speed_for("+10%") == 1.1 and st.speed_for("-50%") == 0.7 and st.speed_for("+60%") == 1.6
    assert "받는 중" in st.status_text({}) or "받지 못" in st.status_text({})
    assert "꺼져" in st.status_text({"supertonic": False})


def test_voice_list_has_supertonic_and_presets_valid():
    vals = [v for v, _ in voices.all_voices()]
    assert sum(v.startswith("supertonic:") for v in vals) == 10 and vals[-1] == "local"
    for _n, v, _r, _p in voices.PRESETS:
        assert v in vals


def test_first_words_are_spoken_before_sentence_ends():
    out, rest = split_sentences("네, 지금 서울은 맑고 기온은 영하", first=True)
    assert out == []   # 앞 8글자 안의 쉼표("네,")에서는 자르지 않음
    out, rest = split_sentences("지금 확인해 봤어요 서울은 맑고", first=True)
    assert out == ["지금 확인해 봤어요"] and rest == "서울은 맑고"
    assert split_sentences("지금 확인해 봤어요 서울은 맑고")[0] == []      # 두 번째부터는 문장 끝까지
    assert split_sentences("지금 서울은 맑고 기온은 영하", first=True)[0] == []   # '~고'에서는 안 자름
    assert split_sentences("네 알겠습니다", first=True)[0] == []        # 너무 짧으면 그대로
    assert split_sentences("3.5도예요", first=True)[0] == []


def test_tagged_stream_cuts_only_first_piece():
    state = {"action": "none"}
    pieces = ["@none 오늘 일정을 확인해 보니, ", "오후에 회의가 있고, ", "저녁은 비어 있어요."]
    got = list(_tagged_sentences(iter(pieces), state))
    assert got[0] == "오늘 일정을 확인해 보니,"
    assert got[1:] == ["오후에 회의가 있고, 저녁은 비어 있어요."]
