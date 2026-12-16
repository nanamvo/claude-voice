"""v.62: 말 알아듣기(귀), 화면 보고 누르기(눈·손), 확실한 멈춤, 노치가 말하다 사라지지 않기, 주고받는 대화."""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import actions  # noqa: E402
import audio  # noqa: E402
import brain as brain_mod  # noqa: E402
import colloquial  # noqa: E402
import hotkey  # noqa: E402
import intent_ai  # noqa: E402
import screen_find  # noqa: E402
import winctl  # noqa: E402
from assistant import Assistant  # noqa: E402
from audio import Segment  # noqa: E402
from commands import parse  # noqa: E402
from config import load_settings  # noqa: E402
from text_utils import find_wake  # noqa: E402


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


def _seg(text, conf=1.0, wake_hit=False):
    now = time.time()
    return Segment(text, b"\0\0" * 1600, now - 1, now, now, conf=conf, wake_hit=wake_hit)


# ------------------------------------------------------------------ 귀: 받아쓰기
def test_wants_more_waits_for_unfinished_sentence():
    assert audio.wants_more("유튜브에서")
    assert audio.wants_more("그 뭐냐")
    assert not audio.wants_more("유튜브 일시정지 해줘")


def test_mean_conf_and_wake_grammar():
    assert abs(audio.mean_conf([{"conf": 0.5}, {"conf": 1.0}]) - 0.75) < 1e-6
    g = audio.wake_grammar(["클로드", "claude"])
    assert "클로드" in g and "[unk]" in g and "claude" not in g


def test_low_confidence_vosk_does_not_take_fast_path():
    a = _a()
    assert not a._vosk_sure(_seg("유튜브 일시정지", conf=0.5))
    assert a._vosk_sure(_seg("유튜브 일시정지", conf=0.95))


def test_cloud_lookalike_is_not_a_strict_wake():
    assert find_wake("클라우드 서비스 요금이", ["클로드"], 0.75, loose=False) is None
    assert find_wake("클로드 지금 몇 시야", ["클로드"], 0.6, loose=False)


def test_false_wake_when_accurate_transcript_has_no_wake_word():
    a = _a()
    a.awake_until = time.time() + 20
    a._last_engine = "deepgram"
    assert a._false_wake(_seg("클로드 요금이"), "클라우드 요금이 오른대요")
    assert not a.awake
    a._last_engine = "deepgram"
    assert not a._false_wake(_seg("클로드 몇 시야"), "클로드 몇 시야")


def test_alt_transcript_goes_to_intent_ai():
    msg = intent_ai._user_msg("북어 나옴 틀어줘", [], [], alt="부거 나옴 틀어줘")
    assert "부거 나옴" in msg


# ------------------------------------------------------------------ 귀: 일상 말·은어
def test_colloquial_words_are_understood():
    assert parse("담 곡").params == {"cmd": "next"}
    assert parse("스샷 찍어줘").kind == "hotkey"
    assert parse("소리 너무 작아").params.get("dir") == "up"
    assert parse("디코 꺼줘").params == {"name": "디스코드"}


def test_tomorrow_short_form_is_tomorrow():
    r = parse("낼 아침 7시에 깨워줘")
    assert r.kind == "reminder"
    from datetime import datetime, timedelta
    assert r.params["due"].date() == (datetime.now() + timedelta(days=1)).date()


def test_glossary_hint_for_slang_but_reply_rules_stay_polite():
    msg = intent_ai._user_msg("이 겜 ㄹㅇ 갓겜이네 너프 먹었대", [], [])
    assert "갓겜=" in msg and "너프=" in msg
    sysmsg = brain_mod._system("지훈", "")
    assert "따라 쓰지 않고" in sysmsg and "존댓말" in sysmsg
    assert "따라 쓰지 않는다" in brain_mod.STREAM_RULES


def test_short_reactions_are_not_ignored_by_rules():
    assert "짧은 반응은 너한테 한 말" in brain_mod.STREAM_RULES


# ------------------------------------------------------------------ 확실한 멈춤
def test_stop_everything_cancels_speech_answer_and_agent():
    a = _a()
    calls = []
    a.speaker.interrupt = lambda *k: calls.append("interrupt")
    a.brain.cancel = threading.Event()

    class Ag:
        stop = threading.Event()
    a.agent = Ag()
    a.awake_until = time.time() + 20
    a.pending = {"type": "x"}
    a.stop_everything("시험")
    assert calls == ["interrupt"] and a.brain.cancel.is_set() and Ag.stop.is_set()
    assert not a.awake and a.pending is None and a.hidden == 1


def test_stop_hides_notch_even_while_speaking():
    a = _a()
    a.speaker.speaking.set()
    try:
        a.stop_everything("시험")
        assert a.hidden == 1
    finally:
        a.speaker.speaking.clear()


def test_notch_tap_stops_while_listening():
    src = (Path(__file__).resolve().parents[1] / "app" / "overlay.py").read_text(encoding="utf-8")
    assert '"speaking", "thinking", "listening"' in src


def test_hotkey_parse():
    assert hotkey.parse("ctrl+alt+q") == (0x3, ord("Q"))
    assert hotkey.parse("Ctrl + Shift + F9") == (0x6, 0x78)
    assert hotkey.parse("q") is None          # 조합키 없는 글자 하나는 안 됨
    assert hotkey.parse("ctrl+alt+q+w") is None


# ------------------------------------------------------------------ 노치가 말하다 사라지지 않기
def test_notch_not_hidden_while_speaking_then_lingers_as_listening():
    a = _a()
    a.speaker.speaking.set()
    a._end_conversation()               # 말하는 도중에 대화가 끝나도
    assert a.hidden == 0                # 노치는 그대로
    a.speaker.speaking.clear()
    a.speaker.last_spoke_end = time.time()
    a._speech_tick(time.time())
    assert a.hidden == 0                # 말을 막 마쳤으면 아직 안 숨김
    a._speech_tick(time.time() + a._linger() + 0.1)
    assert a.hidden == 1                # 몇 초 지나서 숨김


def test_after_speaking_in_conversation_shows_listening():
    a = _a()
    a.awake_until = time.time() + 20
    a.speaker.speaking.set()
    a._speech_tick(time.time())
    a.speaker.speaking.clear()
    a.speaker.last_spoke_end = time.time()
    a._speech_tick(time.time())
    assert ("listening", None) in a.shown


# ------------------------------------------------------------------ 주고받는 대화
def test_echo_of_own_reply_is_ignored():
    a = _a()
    a._last_reply = "오늘 서울은 맑고 영하 3도예요."
    assert a._is_echo("오늘 서울은 맑고 영하 3도")
    assert not a._is_echo("그럼 내일은 어때")


def test_follow_up_turn_limit_and_media_guard():
    a = _a()
    a.awake_until = time.time() + 20
    a._follow_turns = 6
    assert a._follow_up_blocked("그럼 내일은")
    assert not a.awake
    b = _a()
    b.awake_until = time.time() + 20
    b.speaker.last_spoke_end = time.time() - 30
    b._media_on = lambda: True
    assert b._follow_up_blocked("오늘 진짜 맛있다")
    b.speaker.last_spoke_end = time.time()
    assert not b._follow_up_blocked("그럼 내일은")


def test_multi_turn_with_short_reaction_keeps_talking():
    """'아 진짜?' 같은 짧은 반응도 받아 주고, 대화가 이어짐 (일방적이지 않게)."""
    a = _a()
    replies = iter([["오늘 서울은 맑아요."], ["네, 오후에는 조금 더 따뜻해져요."]])
    texts = []

    class B:
        available = True
        cancel = threading.Event()

        def chat_stream(self, text, follow_up, state, context=""):
            texts.append((text, follow_up))
            state["action"] = "none"
            return iter(next(replies))

        def reset(self):
            pass
    a.brain = B()
    a.speaker.say_stream = lambda gen, **k: a.said.append("".join(gen)) or a.said[-1]
    a.speaker.filler_said = False
    a.awake_until = time.time() + 20
    a._chat("오늘 날씨 어때", False)
    a._chat("아 진짜?", True)
    assert texts[1] == ("아 진짜?", True)
    assert a.awake and len(a.said) == 2


# ------------------------------------------------------------------ 눈·손: 화면에 뜬 제목부터
def test_sound_alike_match_finds_on_screen_title():
    items = [screen_find.Item("홈", 10, 10), screen_find.Item("Shorts", 10, 40),
             screen_find.Item("님도 하셈 부거 나옴 - 버거 먹방 조회수 3.2만회 2일 전", 400, 300),
             screen_find.Item("북어국 끓이는 법 조회수 10만회", 400, 500)]
    hit = screen_find.best_match("님도 하셈 북어 나옴", items)
    assert hit and "부거 나옴" in hit.name and (hit.x, hit.y) == (400, 300)
    assert screen_find.best_match("아이유 라일락", items) is None


def test_play_uses_screen_title_before_searching(monkeypatch):
    """실제 일: 화면에 '부거 나옴' 영상이 떠 있었는데 새 창에서 '북어국'을 틀었던 문제."""
    a = _a()
    yt = winctl.Win(77, "YouTube", "chrome.exe")
    monkeypatch.setattr(winctl, "youtube_window", lambda: yt)
    monkeypatch.setattr(winctl, "focus", lambda w: True)
    monkeypatch.setattr(screen_find, "_FAKE_ITEMS",
                        lambda h: [screen_find.Item("님도 하셈 부거 나옴", 500, 320)])
    clicked, searched = [], []
    import screen_control
    monkeypatch.setattr(screen_control, "click", lambda x, y, **k: clicked.append((x, y)))
    monkeypatch.setattr(actions, "youtube", lambda *k, **kw: searched.append(k) or True)
    monkeypatch.setattr(a, "_verify_youtube_later", lambda *k, **kw: None)
    from commands import Intent
    a.run_intent(Intent("youtube", {"query": "님도 하셈 북어 나옴", "play": True}),
                 "유튜브에서 님도 하셈 북어 나옴 틀어줘", False)
    assert clicked == [(500, 320)] and searched == []
    assert any("화면에 있던" in s for s in a.said)


def test_play_searches_when_nothing_similar_on_screen(monkeypatch):
    a = _a()
    monkeypatch.setattr(winctl, "youtube_window", lambda: winctl.Win(77, "YouTube", "chrome.exe"))
    monkeypatch.setattr(screen_find, "_FAKE_ITEMS", lambda h: [screen_find.Item("다른 영상 제목", 1, 1)])
    searched = []
    monkeypatch.setattr(actions, "youtube", lambda *k, **kw: searched.append(k) or False)
    from commands import Intent
    a.run_intent(Intent("youtube", {"query": "아이유 라일락", "play": True}), "아이유 라일락 틀어줘", False)
    assert searched


# ------------------------------------------------------------------ 집 PC 받아쓰기 비교
def test_bench_has_fast_reads_and_measures_fixed_accuracy(tmp_path):
    import stt_bench
    s = stt_bench.Session()
    assert any(x.startswith(stt_bench.FAST_PREFIX) for x in s.sentences)
    while not s.current().startswith(stt_bench.FAST_PREFIX):
        s.add(b"\0\0" * 16000)
    assert "빠르게" in s.prompt() and stt_bench.FAST_PREFIX not in s.prompt()

    class Eng:
        def __init__(self, out):
            self.out = out

        def transcribe(self, audio):
            return self.out
    clips = [("유튜브 일시정지", b"\0\0" * 16000), (stt_bench.FAST_PREFIX + "유튜브 일시정지", b"\0\0" * 16000)]
    res = stt_bench.run(clips, [], tmp_path, extra={"deepgram": Eng("유튜브 1시정지")}, names=["유튜브"])
    r = res[0]
    assert r.accuracy_pct < 100 and r.fixed_pct == 100     # 고친 뒤에는 맞음
    stt_bench.save_clips(tmp_path / "b", clips)
    again, _ = stt_bench.load_clips(tmp_path / "b")
    assert [x for x, _ in again] == [x for x, _ in clips]


# --- Silero 말 끝 확인 / 헷갈리는 소리 짝 ---

def _gate(prob):
    import numpy as np
    from audio import SpeechGate

    class Fake:
        calls = 0

        def __call__(self, audio, num_samples=512, context_size_samples=64):
            Fake.calls += 1
            assert audio.size % num_samples == 0
            return np.full((audio.size // num_samples, 1), prob, dtype=np.float32)
    return SpeechGate(model=Fake()), Fake


def test_speech_gate_keeps_segment_open_while_speaking():
    g, fake = _gate(0.9)
    blk = b"\x00\x01" * 800
    alive = [g.feed(blk, 10 + i * 0.05) for i in range(8)]
    assert fake.calls >= 1
    assert alive[-1] is True


def test_speech_gate_says_silence_when_no_speech():
    g, _ = _gate(0.1)
    blk = b"\x00\x01" * 800
    assert not any(g.feed(blk, 10 + i * 0.05) for i in range(8))


def test_speech_gate_turns_off_on_error():
    from audio import SpeechGate

    class Broken:
        def __call__(self, *a, **k):
            raise TypeError("다른 버전")
    g = SpeechGate(model=Broken())
    blk = b"\x00\x01" * 800
    for i in range(8):
        assert g.feed(blk, i * 0.05) is False
    assert g.model is None


def test_speech_gate_disabled_without_model():
    from audio import SpeechGate
    g = SpeechGate(enabled=False)
    assert g.model is None and g.feed(b"\x00\x00" * 800, 1.0) is False


def test_confusable_pairs_go_to_ai_hint_not_rewrite():
    import correct
    assert "부거/버거" in correct.ai_prompt("님도 하셈 부거 나옴", [])
    # 제목에 쓰인 '부거'를 규칙으로 함부로 바꾸지 않음
    assert "부거" in correct.local_fix("님도 하셈 부거 나옴", [])
