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


def test_short_reactions_only_answered_when_they_answer_my_question():
    # 2026-12-17 지훈: 친구와 대화할 때 마구 반응 -> 짧은 반응은 내 질문의 대답일 때만
    assert "네가 방금 물어본 것에 대한 대답일 때만" in brain_mod.STREAM_RULES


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


# ------------------------------------------------------------------ v.63 하고 나서 확인 (눈)
def test_open_check_ok_when_window_appears(monkeypatch):
    a = _a()
    monkeypatch.setattr(winctl, "find", lambda n, apps=None: ([winctl.Win(5, "메모장", "notepad.exe")], False))
    assert a._check_opened("메모장", r"C:\Windows\notepad.exe", wait=0.2, poll=0.05) == "ok"


def test_open_check_retries_once_when_nothing_opened(monkeypatch):
    a = _a()
    opened = []
    launches = []
    monkeypatch.setattr(winctl, "find", lambda n, apps=None: (list(opened), False))
    monkeypatch.setattr(actions, "process_running", lambda t: False)
    monkeypatch.setattr(actions, "launch", lambda t: launches.append(t) or opened.append(winctl.Win(5, "메모장", "notepad.exe")))
    assert a._check_opened("메모장", r"C:\Windows\notepad.exe", wait=0.2, poll=0.05) == "retried_ok"
    assert len(launches) == 1


def test_open_check_does_not_relaunch_running_program(monkeypatch):
    """트레이로만 켜지는 프로그램(디스코드 등)을 두 번 켜지 않음."""
    a = _a()
    launches = []
    monkeypatch.setattr(winctl, "find", lambda n, apps=None: ([], False))
    monkeypatch.setattr(actions, "process_running", lambda t: True)
    monkeypatch.setattr(actions, "launch", lambda t: launches.append(t))
    assert a._check_opened("디스코드", r"C:\x\Discord.exe", wait=0.1, poll=0.05) == "running"
    assert launches == []


def test_open_check_skips_games_and_sites():
    a = _a()
    assert a._check_opened("크롬", "https://x.com", wait=0.1) == "skip"
    assert a._check_opened("더지랜드", "curseforge-instance:더지랜드", wait=0.1) == "skip"


def test_switch_window_retries_focus_and_admits_failure(monkeypatch):
    a = _a()
    target = winctl.Win(9, "카카오톡", "kakaotalk.exe")
    other = winctl.Win(3, "크롬", "chrome.exe")
    tries = []
    monkeypatch.setattr(winctl, "find", lambda n, apps=None: ([target], False))
    monkeypatch.setattr(winctl, "focus", lambda w: tries.append(w.hwnd) or True)
    monkeypatch.setattr(winctl, "foreground", lambda: other)
    from commands import Intent
    a.run_intent(Intent("switch_window", {"name": "카카오톡"}), "카톡으로 바꿔줘", False)
    assert tries == [9, 9]
    assert "못 가져왔어요" in a.said[-1]
    monkeypatch.setattr(winctl, "foreground", lambda: target)
    a.run_intent(Intent("switch_window", {"name": "카카오톡"}), "카톡으로 바꿔줘", False)
    assert "바꿨어요" in a.said[-1]


# ------------------------------------------------------------------ v.63 듣기 값 자동 맞춤
def _tune(tmp_path):
    import autotune
    return autotune.AutoTune(path=tmp_path / "autotune.json")


def test_autotune_learns_pauses_and_bumps_when_cut(tmp_path):
    t = _tune(tmp_path)
    assert t.end_silence() == 0.8
    now = 1000.0
    for i in range(10):    # 문장 안에서 0.5초쯤 쉬는 사람
        t.note_segment([0.45, 0.5, 0.55], now + i * 10, now + i * 10 + 3)
    learned = t.end_silence()
    assert 0.7 <= learned <= 0.8
    # 넘기자마자 0.3초 만에 말이 이어짐 = 잘림 -> 더 기다림
    t.note_segment([], now + 93.3, now + 95)
    assert t.end_silence() > learned
    t.save(force=True)
    again = _tune(tmp_path)
    assert again.end_silence() == t.end_silence()


def test_autotune_sensitivity_follows_room_and_false_wakes(tmp_path):
    t = _tune(tmp_path)
    for _ in range(40):
        t.note_levels(600, 300)          # 시끄러운 방에서 작게 말함 (2배)
    quiet_voice = t.sensitivity()
    t2 = _tune(tmp_path)
    for _ in range(40):
        t2.note_levels(1800, 300)        # 보통 방, 보통 크기 (6배)
    assert quiet_voice > t2.sensitivity()
    before = t2.sensitivity()
    t2.false_wake()
    t2.false_wake()
    assert t2.sensitivity() < before


def test_autotune_wake_threshold_never_lets_cloud_in(tmp_path):
    from text_utils import find_wake
    t = _tune(tmp_path)
    for _ in range(5):
        t.near_miss()
        t.woke()
    thr = t.wake_confirm_threshold(0.75)
    assert thr < 0.75 and thr >= 0.7
    assert not find_wake("클라우드 저장 공간", ["클로드"], thr, loose=False)
    t.false_wake()
    t.false_wake()
    t.false_wake()
    assert t.wake_rescue_threshold(0.7) > 0.7


def test_assistant_uses_autotune_by_default_and_settings_when_off():
    a = _a()
    assert a.tune is not None
    a.settings["wake_sensitivity"] = 0.9
    assert a._threshold() <= 0.82          # 자동이면 설정 창 값 무시
    s = load_settings()
    s["auto_tune"] = False
    s["stt_engine"] = "vosk"
    s["wake_sensitivity"] = 0.9
    b = Assistant(settings=s, start_audio=False)
    assert b.tune is None and b._threshold() == 0.9


def test_listener_uses_tuned_end_silence(tmp_path):
    t = _tune(tmp_path)
    t.bump = 0.3
    lis = audio.Listener("x", lambda s: None, tune=t)
    assert lis.tune is t and t.end_silence(lis.end_silence) == 1.1


def test_frequent_names_become_hints_without_setup(monkeypatch):
    import history
    a = _a()
    items = [{"kind": "youtube", "title": "님도 하셈", "at": "2026-12-16T10:00:00"},
             {"kind": "youtube", "title": "님도 하셈", "at": "2026-12-16T11:00:00"},
             {"kind": "open_app", "title": "더지랜드", "at": "2026-12-16T11:00:00"},
             {"kind": "open_app", "title": "더지랜드", "at": "2026-12-16T12:00:00"},
             {"kind": "open_app", "title": "더지랜드", "at": "2026-12-16T13:00:00"},
             {"kind": "search", "title": "한 번만 찾은 것", "at": "2026-12-16T13:00:00"},
             {"kind": "chat", "title": "잡담", "at": "2026-12-16T13:00:00"}]
    monkeypatch.setattr(history, "items", lambda: items)
    monkeypatch.setattr(history, "enabled", lambda s: True)
    assert a._frequent_names() == ["더지랜드", "님도 하셈"]
    a._terms = (0, [])
    terms = a._stt_terms()
    assert "더지랜드" in terms and len(terms) <= 50 and len(terms) == len(set(terms))
    monkeypatch.setattr(history, "enabled", lambda s: False)
    assert a._frequent_names() == []


# ------------------------------------------------------------------ v.63: 여러 번 주고받는 대화 재생 시험
class _ScriptBrain:
    """정해 둔 대답을 차례로 주는 가짜 AI. (대답, 표시) 묶음."""
    available = True

    def __init__(self, script):
        self.script = list(script)
        self.cancel = threading.Event()
        self.seen = []

    def chat_stream(self, text, follow_up, state, context=""):
        self.seen.append((text, follow_up))
        reply, act = self.script.pop(0)
        state["action"] = act
        return iter([reply] if reply else [])

    def reset(self):
        pass


def _talker(script):
    a = _a()
    a.brain = _ScriptBrain(script)
    a.speaker.say_stream = lambda gen, **k: a.said.append("".join(gen)) or a.said[-1]
    a.speaker.filler_said = False
    a.awake_until = time.time() + 20
    return a


def test_five_turn_conversation_stays_open():
    """질문 -> '그럼 내일은?' -> '왜?' -> '아 그렇구나' -> '고마워': 매번 앞 대화를 이어서 받음."""
    a = _talker([("오늘은 맑아요.", "none"), ("내일은 비가 와요.", "none"),
                 ("저기압이 들어와서요.", "none"), ("네, 우산 챙기세요.", "none")])
    a._chat("오늘 날씨 어때", False)
    for t in ["그럼 내일은?", "왜?", "아 그렇구나"]:
        a.speaker.last_spoke_end = time.time()
        assert not a._follow_up_blocked(t)
        a._chat(t, True)
        assert a.awake
    assert [f for _, f in a.brain.seen] == [False, True, True, True]
    assert len(a.said) == 4


def test_ask_back_then_one_word_answer():
    """비서가 되물으면 '서울' 한 마디 대답도 받아서 이어감 (일방적이지 않게)."""
    a = _talker([("어느 지역 날씨를 알려 드릴까요?", "none"), ("서울은 지금 영하 2도예요.", "none")])
    a._chat("날씨 알려줘", False)
    a._last_reply = "어느 지역 날씨를 알려 드릴까요?"
    a.speaker.last_spoke_end = time.time()
    assert not a._follow_up_blocked("서울")
    a._chat("서울", True)
    assert a.brain.seen[-1] == ("서울", True) and "영하" in a.said[-1]


def test_own_question_heard_back_is_not_answered():
    a = _talker([])
    a._last_reply = "어느 지역 날씨를 알려 드릴까요?"
    a.speaker.last_spoke_end = time.time()
    assert a._follow_up_blocked("어느 지역 날씨를 알려")


def test_side_talk_once_keeps_listening_twice_ends():
    """옆 사람과 한 말 한 번은 넘기고 계속 듣고, 두 번 연속이면 조용히 끝냄."""
    a = _talker([("", "ignore"), ("", "ignore")])
    a._chat("엄마 나 밥 먹고 갈게", True)
    assert a.awake and not any(a.said)
    a._chat("응 이따 봐", True)
    assert not a.awake and not any(a.said)


def test_reply_after_side_talk_resets_count():
    a = _talker([("", "ignore"), ("네, 5시에 알려 드릴게요.", "none"), ("", "ignore")])
    a._chat("엄마 잠깐만", True)
    a._chat("5시에 알려줘", True)
    a._chat("응 알았어", True)
    assert a.awake            # 사이에 진짜 대화가 있었으니 한 번 넘긴 것만으로 끝내지 않음


def test_called_turn_is_never_ignored():
    """'클로드'라고 부르고 한 말을 AI 가 무시하려 하면 한 번 더 물어서 꼭 대답함."""
    a = _talker([("", "ignore"), ("네, 지금 3시예요.", "none")])
    a._chat("지금 몇 시야", False)
    assert len(a.brain.seen) == 2 and "3시" in a.said[-1]


def test_stop_resets_follow_up_turns():
    a = _talker([])
    a._follow_turns = 5
    a.stop_everything("시험")
    assert a._follow_turns == 0 and not a.awake


# ------------------------------------------------------------------ v.65: 'X 잊어', '오늘 뭐 했어'
def test_forget_memo_by_words():
    import convo_memory
    from config import data_dir
    f = data_dir() / "memo.txt"
    f.write_text("12-16 10:00\t내 차는 아반떼야\n12-16 10:01\t금요일 회식 7시\n", encoding="utf-8")
    assert convo_memory.memo_forget("점심 약속") == []                     # 낱말이 다 들어 있어야 지움
    assert convo_memory.memo_forget("내 차 아반떼라고 한") == ["내 차는 아반떼야"]
    assert "회식" in f.read_text(encoding="utf-8") and "아반떼" not in f.read_text(encoding="utf-8")
    assert convo_memory.memo_forget(None) == []                          # 무엇인지 모르면 안 지움
    f.unlink()


def test_forget_command_falls_back_to_memo():
    from config import data_dir
    f = data_dir() / "memo.txt"
    f.write_text("12-16 10:01\t금요일 회식 7시\n", encoding="utf-8")
    a = _a()
    a.run_intent(parse("금요일 회식 기억한 거 지워"), "금요일 회식 기억한 거 지워", False)
    assert "잊었어요" in a.said[-1] and "회식" not in f.read_text(encoding="utf-8")
    f.unlink()


def test_day_summary_counts_and_last():
    from datetime import datetime
    import history
    history.clear()
    now = datetime(2026, 12, 16, 15, 0)
    for i, (k, t) in enumerate([("youtube", "부거 나옴"), ("youtube", "아이유"), ("open_app", "디스코드")]):
        history.add(k, t, title=t, target=f"x{i}", now=datetime(2026, 12, 16, 10 + i, 0), settings={})
    msg = history.day_summary("오늘", now=now, memos=1)
    assert msg.startswith("오늘은 영상 2번") and "프로그램 1번" in msg and "메모 1개" in msg
    assert "오후 12시쯤 디스코드" in msg
    assert history.day_summary("어제", now=now) == ""
    history.clear()


def test_day_log_phrases():
    for t in ["오늘 한 일 알려줘", "오늘 하루 정리해줘", "오늘 뭐 했어"]:
        assert parse(t).kind == "recall", t


def test_reduce_motion_setting():
    import motion
    assert motion.reduced({"reduce_motion": True}) is True
    assert motion.reduced({"reduce_motion": "off"}) is False
    assert motion.reduced({}) is False          # 윈도우가 아니면 '자동'은 꺼짐


def test_progress_line_shapes():
    from app.assistant import progress_line
    assert progress_line(2, 5, "검색창 누르기") == "2/5 · 검색창 누르기"
    assert progress_line(3, 0, "click") == "3단계 · 누르는 중"
    assert progress_line(0, 0, "") == "하는 중"
    assert progress_line(1, 2, "아주아주아주 긴 단계 이름이 여기에 들어갑니다 정말로").endswith("…")


def test_recipe_replay_reports_progress(monkeypatch):
    from app import recipes
    monkeypatch.setenv("CLAUDE_VOICE_DRYRUN", "1")
    seen = []
    r = {"steps": [{"type": "wait", "sec": 0, "label": "기다리기"},
                   {"type": "wait", "sec": 0, "label": "또 기다리기"}]}
    recipes.replay(r, lambda q: True, None, on_step=lambda n, t, l: seen.append((n, t, l)))
    assert seen[:2] == [(1, 2, "기다리기"), (2, 2, "또 기다리기")]


def test_click_by_name_parse():
    from app import commands
    i = commands.parse("확인 버튼 눌러")
    assert i.kind == "click_text" and i.params["name"] == "확인" and not i.params["risky"]
    assert commands.parse("광고 건너뛰기 클릭해").params["name"] == "광고 건너뛰기"
    assert commands.parse("삭제 눌러 줘").params["risky"]
    assert commands.parse("결제 버튼 눌러줘").params["hands_off"]
    assert commands.parse("엔터 눌러").kind == "hotkey"
    assert commands.parse("esc 눌러").params["keys"] == ["esc"]
    assert commands.parse("한 번 더 눌러").kind == "again"
    assert commands.parse("이거 눌러").kind != "click_text"


def test_button_match_prefers_exact_short():
    from app import screen_find as sf
    items = [sf.Item("다음 영상: 부거 나옴 조회수 3만회", 10, 10), sf.Item("다음", 50, 50), sf.Item("확인", 70, 70)]
    assert sf.button_match("다음", items).x == 50
    assert sf.button_match("화긴", items).name == "확인"
    assert sf.button_match("구독", items) is None


class _ClickUI:
    def show(self, *a, **k):
        pass


def test_click_text_flow(monkeypatch):
    import sys
    import types
    from app import assistant as A
    from app import screen_find as sf
    clicks, said = [], []
    fake_ctl = types.SimpleNamespace(click=lambda x, y, *a, **k: clicks.append((x, y)))
    fake_win = types.SimpleNamespace(foreground=lambda: types.SimpleNamespace(hwnd=1, title="앱"),
                                     own_focus=lambda: False, focus=lambda w: True)
    monkeypatch.setitem(sys.modules, "screen_control", fake_ctl)
    monkeypatch.setitem(sys.modules, "winctl", fake_win)
    monkeypatch.setattr(sf, "items_on_screen", lambda h, timeout=4.0: [sf.Item("확인", 5, 6), sf.Item("삭제", 7, 8),
                                                                       sf.Item("결제하기", 9, 9)])
    monkeypatch.setitem(sys.modules, "screen_find", sf)
    a = A.Assistant.__new__(A.Assistant)
    a.settings, a.pending, a.ui = {}, None, _ClickUI()
    a._say = lambda m, **k: said.append(m)
    a._remember = lambda *x, **k: None
    a._screen_routes = lambda: []
    a._click_text({"name": "확인"}, "확인 눌러")
    assert clicks == [(5, 6)] and "눌렀어요" in said[-1]
    a._click_text({"name": "삭제", "risky": True}, "삭제 눌러")
    assert a.pending["type"] == "click_text" and len(clicks) == 1
    a._click_text({"name": "결제하기"}, "결제하기 눌러")
    assert len(clicks) == 1 and "직접" in said[-1]
    a._click_text({"name": "구독"}, "구독 눌러")
    assert "안 보여요" in said[-1]


def test_sound_key_pronunciation_rules():
    from app.text_utils import sound_key as k
    same = [("국물", "궁물"), ("좋다", "조타"), ("축하", "추카"), ("신라", "실라"), ("합니다", "함니다"),
            ("좋아", "조아"), ("싫어", "시러"), ("북어 나옴", "부거 나옴"), ("게임", "개임"), ("꼭", "곡"),
            ("확인", "화긴"), ("협력", "혐녁"), ("않아", "아나")]
    for a, b in same:
        assert k(a) == k(b), (a, b)
    for a, b in [("다음", "다른"), ("확인", "취소"), ("정지", "재생"), ("구독", "공유"), ("이전", "다음")]:
        assert k(a) != k(b), (a, b)


def test_screen_title_matches_spoken_variants():
    from app import screen_find as sf
    items = [sf.Item("국물 떡볶이 만들기 조회수 2만회", 1, 1), sf.Item("좋아요", 2, 2)]
    assert sf.best_match("궁물 떡뽀끼", items).x == 1
    assert sf.button_match("조아요", items).x == 2


def test_pc_memo_delete_last_and_ask():
    """PC 판: '방금 메모 지워'는 마지막 줄, '메모 지워 줘'는 되물은 뒤 낱말로 지움."""
    from config import data_dir
    f = data_dir() / "memo.txt"
    f.write_text("12-16 10:00\t우유 사기\n12-16 10:01\t세탁소 들르기\n", encoding="utf-8")
    a = _a()
    a.run_intent(parse("방금 메모 지워"), "방금 메모 지워", False)
    assert "세탁소" in a.said[-1] and "세탁소" not in f.read_text(encoding="utf-8")
    a.run_intent(parse("메모 지워 줘"), "메모 지워 줘", False)
    assert a.pending and a.pending["type"] == "memo_forget_ask"
    assert a._handle_pending("우유")
    assert "잊었어요" in a.said[-1] and "우유" not in f.read_text(encoding="utf-8")
    f.unlink()
