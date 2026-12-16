"""v.61: 비서다움 4가지 점검 뒤 고친 것 — 대화 기억 이어가기, '기억해 둬', 틀고 나서 확인, AI 실패 시 규칙으로.

여러 마디 다시 듣기: 앞 대화를 기억해야 알아듣는 말('그거 다시 틀어줘', '아까 말한 거')을
대화가 끝난 뒤에도 알아듣는지 확인합니다.
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import actions  # noqa: E402
import convo_memory  # noqa: E402
import history  # noqa: E402
import winctl  # noqa: E402
from assistant import Assistant  # noqa: E402
from commands import parse  # noqa: E402
from config import data_dir, load_settings  # noqa: E402

VID = "https://www.youtube.com/watch?v=N0lf4nMvTUA"


def _make(monkeypatch):
    monkeypatch.setattr(actions, "first_youtube_video", lambda q, timeout=1.5, hints=None: VID)
    monkeypatch.setattr(actions, "youtube_app_cmd", lambda refresh_sec=600: None)
    s = load_settings()
    s["stt_engine"] = "vosk"
    s["intent_ai"] = False   # 시험에서는 AI 없이 (AI 가 실패한 경우와 같음)
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    a._verify_youtube_later = lambda q, u, wait=8.0: None
    actions.performed.clear()
    return a


# ---- 여러 마디 다시 듣기 (대화가 끝난 뒤에도)
def test_multi_turn_replay_after_conversation_ends(monkeypatch):
    a = _make(monkeypatch)
    a.handle_text("유튜브에서 님도 하셈 북어나옴 틀어줘", follow_up=False)
    assert ("open_url", VID) in actions.performed
    a._end_conversation()
    for t in ("그거 다시 틀어줘", "아까 그 영상 다시 틀어 줘", "아까 말한 거 다시 틀어줘", "방금 틀었던 거 다시 틀어줘"):
        actions.performed.clear()
        a.pending = None
        a.handle_text(t, follow_up=False)
        assert ("open_url", VID) in actions.performed, (t, a.said)


def test_said_then_play_is_youtube_not_chat():
    r = history.parse("아까 말한 거 다시 틀어줘")
    assert r and r.kinds == ("youtube",)
    assert history.parse("아까 말한 거 다시 말해 줘").kinds == ("chat",)


# ---- 대화 기억: 대화가 끝나도, 다시 켜도 10분 안의 말은 이어서
def test_convo_memory_survives_restart(monkeypatch):
    convo_memory.clear()
    convo_memory.add("user", "님도 하셈 북어나옴 틀어줘")
    convo_memory.add("me", "님도 하셈 북어나옴 틀어 드릴게요.")
    convo_memory._items = None          # 프로그램을 다시 켠 것처럼 파일에서 다시 읽음
    import time
    time.sleep(0.2)                     # 뒤에서 저장이 끝나도록
    assert convo_memory.recent()[-1] == ("me", "님도 하셈 북어나옴 틀어 드릴게요.")
    a = _make(monkeypatch)
    a._turns = None
    a._note_turn("user", "그거 다시")
    assert a._turns[0] == ("user", "님도 하셈 북어나옴 틀어줘")


def test_brain_note_carries_earlier_talk_only_when_fresh(monkeypatch):
    convo_memory.clear()
    convo_memory.add("user", "내일 회의 몇 시야")
    convo_memory.add("me", "오전 10시예요.")
    convo_memory.add("user", "아까 말한 거 다시")   # 지금 막 한 말은 빼야 함
    a = _make(monkeypatch)
    a.brain.reset()
    n = a.brain._note(False)
    assert "오전 10시예요." in n and "아까 말한 거 다시" not in n
    a.brain.history = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}]
    assert "오전 10시예요." not in a.brain._note(False)   # 이미 대화 중이면 겹쳐 넣지 않음


def test_convo_memory_off_with_history_setting():
    convo_memory.clear()
    convo_memory.add("user", "기록하지 마", {"remember_history": False})
    assert convo_memory.recent() == []


# ---- '기억해 둬'
def test_remember_phrases():
    i = parse("내 차는 아반떼야 기억해 둬")
    assert i.kind == "memo_add" and i.params == {"text": "내 차는 아반떼야", "fact": True}
    assert parse("기억해 줘 금요일 회식").params["text"] == "금요일 회식"
    assert parse("내가 기억해 달라고 한 거 뭐야").kind == "memo_read"
    assert parse("이거 기억해 둬").kind != "memo_add"          # 화면 순서 기억 같은 말은 그대로
    assert parse("메모해 줘 우유 사기").params == {"text": "우유 사기"}


def test_memo_reaches_answer_ai_without_secrets(monkeypatch):
    f = data_dir() / "memo.txt"
    f.write_text("12-16 10:00\t내 차는 아반떼야\n12-16 10:01\t은행 비밀번호 1234\n12-16 10:02\t계좌 110-123-456789\n",
                 encoding="utf-8")
    assert "아반떼" in convo_memory.memo_note({})            # 기본은 AI 에도 보냄 (사용자가 고름)
    assert convo_memory.memo_note(None) == ""
    note = convo_memory.memo_note({"memo_to_ai": True})
    assert "아반떼" in note and "비밀번호" not in note and "110-123" not in note
    assert convo_memory.memo_note({"memo_to_ai": False}) == ""
    a = _make(monkeypatch)
    a.handle_text("내 차는 아반떼야 기억해 둬", follow_up=False)
    assert a.said[-1].startswith("기억해 둘게요")
    f.unlink()


# ---- 틀고 나서 확인
def _win(title):
    return winctl.Win(1, title, "chrome.exe")


def test_check_ok_when_title_matches(monkeypatch):
    a = _make(monkeypatch)
    msg, pend = a._youtube_check_msg("님도 하셈 북어나옴", VID, _win("님도 하셈 부거나옴 - YouTube"),
                                     actions.youtube_title_of("님도 하셈 부거나옴 - YouTube"), True)
    assert (msg, pend) == ("", None)


def test_check_says_when_opened_in_chrome_tab(monkeypatch):
    a = _make(monkeypatch)
    t = "님도 하셈 부거나옴 - YouTube - Chrome"
    msg, _ = a._youtube_check_msg("님도 하셈 북어나옴", VID, _win(t), actions.youtube_title_of(t), True)
    assert "크롬 탭" in msg


def test_check_offers_next_candidate_and_switches(monkeypatch):
    a = _make(monkeypatch)
    monkeypatch.setattr(actions, "last_candidates", [("N0lf4nMvTUA", "x"), ("abcdefghijk", "님도 하셈 부거나옴 2편")])
    t = "북어국 끓이는 법 - YouTube"
    msg, pend = a._youtube_check_msg("님도 하셈 북어나옴", VID, _win(t), actions.youtube_title_of(t), True)
    assert "다음 후보" in msg and pend["type"] == "youtube_next"
    a.pending = pend
    actions.performed.clear()
    a.handle_text("응", follow_up=True)
    assert ("open_url", "https://www.youtube.com/watch?v=abcdefghijk") in actions.performed


def test_youtube_title_of():
    assert actions.youtube_title_of("(3) 님도 하셈 - YouTube - Chrome") == "님도 하셈"
    assert actions.youtube_title_of("YouTube") == ""


# ---- 오류 복구: 할 일 고르는 AI 가 실패해도 '다시 틀기'는 규칙대로
def test_recall_runs_when_intent_ai_fails(monkeypatch):
    import intent_ai
    a = _make(monkeypatch)
    a.handle_text("유튜브에서 님도 하셈 북어나옴 틀어줘", follow_up=False)
    a._end_conversation()
    a.settings["intent_ai"] = True
    monkeypatch.setattr(intent_ai, "ready", lambda s: True)
    monkeypatch.setattr(intent_ai, "ask", lambda *x, **k: None)
    monkeypatch.setattr(type(a.brain), "available", property(lambda self: True))
    monkeypatch.setattr(a, "_chat", lambda *x, **k: (_ for _ in ()).throw(AssertionError("chat 으로 가면 안 됨")))
    actions.performed.clear()
    a.handle_text("아까 그 영상 다시 틀어 줘", follow_up=False)
    assert ("open_url", VID) in actions.performed, a.said
