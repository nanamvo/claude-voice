"""화면 직접 조작, 안전 멈춤, 예약 허용 스위치, 한 번 해 본 순서 기억하기."""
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
import computer_agent as ca  # noqa: E402
import recipes  # noqa: E402
import screen_control as sc  # noqa: E402
from assistant import Assistant  # noqa: E402
from brain import _tagged_sentences  # noqa: E402
from commands import parse  # noqa: E402
from config import load_settings  # noqa: E402


def fake_model(steps):
    it = iter(steps)

    def model(settings, goal, shot, history, fg, hint, **kw):
        try:
            return dict(next(it)), "fake"
        except StopIteration:
            return {"type": "done", "risk": "none", "summary": "끝"}, "fake"
    return model


def clicks():
    return [p for p in actions.performed if p[0] == "click"]


def setup_function(_):
    actions.performed.clear()
    recipes.forget_all()


# ---------------------------------------------------------------- 화면 사진 크기
def test_fit_size_keeps_claude_from_shrinking():
    w, h = sc.fit_size(1920, 1080)
    assert w <= 1568 and h <= 1568 and abs(w / h - 1920 / 1080) < 0.02
    shot = sc.screenshot()
    assert (shot.width, shot.height) == (w, h)
    # 사진 기준 좌표 -> 실제 화면 좌표
    assert shot.to_screen(w / 2, h / 2) == (960, 540)


# ---------------------------------------------------------------- 안전 분류
def test_classify_keywords_override_model():
    assert ca.classify({"type": "click", "label": "결제하기", "risk": "none"}) == "payment"
    assert ca.classify({"type": "click", "label": "Place order", "risk": "none"}) == "payment"
    assert ca.classify({"type": "type", "label": "비밀번호", "text": "x", "risk": "none"}) == "password"
    assert ca.classify({"type": "click", "label": "모두 동의", "risk": "none"}) == "terms"
    assert ca.classify({"type": "click", "label": "예약하기", "risk": "none"}) == "booking"
    assert ca.classify({"type": "click", "label": "보내기", "risk": "none"}) == "irreversible"
    assert ca.classify({"type": "click", "label": "삭제", "risk": "none"}) == "delete"
    assert ca.classify({"type": "key", "keys": ["win", "r"], "risk": "none"}) == "system"
    assert ca.classify({"type": "key", "keys": ["shift", "delete"], "risk": "none"}) == "delete"
    assert ca.classify({"type": "type", "text": "dir", "risk": "none"}, {"process": "cmd.exe"}) == "system"
    assert ca.classify({"type": "click", "label": "장바구니 담기", "risk": "none"}) == "none"
    assert ca.classify({"type": "click", "label": "검색", "risk": "none"}) == "none"
    # AI 가 더 조심스럽게 표시하면 그걸 따름
    assert ca.classify({"type": "click", "label": "확인", "risk": "booking"}) == "booking"


# ---------------------------------------------------------------- 조작 반복
def _run(steps, settings=None, answer=True):
    asked = []
    agent = ca.Agent("테스트", dict(settings or {}), say=lambda t: None,
                     confirm=lambda q: asked.append(q) or answer, model=fake_model(steps))
    return agent.run(), asked


def test_agent_clicks_then_done():
    res, asked = _run([{"type": "click", "x": 728, "y": 409, "label": "날씨", "risk": "none"},
                       {"type": "type", "text": "서울", "label": "검색창", "risk": "none"},
                       {"type": "done", "risk": "none", "summary": "날씨를 열었어요."}])
    assert res.status == "done" and res.message == "날씨를 열었어요."
    assert len(res.steps) == 2 and res.steps[0]["ax"] == 960 and not asked
    assert ("type_text", "서울") in actions.performed


def test_payment_and_password_are_handed_over_without_click():
    res, _ = _run([{"type": "click", "x": 10, "y": 10, "label": "결제하기", "risk": "none"}])
    assert res.status == "handed_over" and "결제" in res.message and not clicks()
    res, _ = _run([{"type": "type", "text": "1234", "label": "비밀번호 입력", "risk": "none"}])
    assert res.status == "handed_over" and ("type_text", "1234") not in actions.performed
    res, _ = _run([{"type": "hand_over", "risk": "captcha", "thought": "캡차"}])
    assert res.status == "handed_over"


def test_booking_needs_switch_and_spoken_yes():
    step = [{"type": "click", "x": 10, "y": 10, "label": "예약 확정", "risk": "booking", "summary": "7시 예약"}]
    res, asked = _run(step, {"allow_booking": False})
    assert res.status == "blocked" and "예약 허용" in res.message and not clicks() and not asked
    res, asked = _run(step, {"allow_booking": True}, answer=False)
    assert res.status == "declined" and not clicks() and asked == ["7시 예약. 진행할까요?"]
    res, asked = _run(step, {"allow_booking": True}, answer=True)
    assert res.status == "done" and len(clicks()) == 1


def test_send_and_delete_ask_first():
    res, asked = _run([{"type": "click", "x": 5, "y": 5, "label": "보내기", "risk": "none",
                        "summary": "민수에게 메시지 보내기"}], answer=False)
    assert res.status == "declined" and asked and not clicks()
    res, asked = _run([{"type": "key", "keys": ["shift", "delete"], "risk": "none"}], answer=False)
    assert res.status == "declined" and asked


def test_repeating_same_action_stops():
    same = {"type": "click", "x": 5, "y": 5, "label": "다음", "risk": "none"}
    res, _ = _run([same] * 5)
    assert res.status == "failed" and len(clicks()) == 2


# ---------------------------------------------------------------- 기억하기
def test_remember_match_and_forget():
    recipes.remember("네이버 날씨 열어줘", [{"type": "open_url", "url": "https://naver.com", "risk": "none"},
                                       {"type": "click", "ax": 100, "ay": 200, "risk": "none"}])
    assert recipes.match("네이버 날씨 열어 줘")["phrase"] == "네이버 날씨 열어줘"
    assert recipes.match("유튜브 켜줘") is None
    assert recipes.forget("네이버 날씨")["phrase"] == "네이버 날씨 열어줘"
    assert recipes.load() == []


def test_recipe_with_typing_needs_same_words():
    recipes.remember("민수한테 늦는다고 보내줘", [{"type": "type", "text": "조금 늦어", "risk": "none"}])
    assert recipes.match("민수한테 늦는다고 보내줘")
    assert recipes.match("민수한테 밥 먹자고 보내줘") is None


def test_replay_reasks_risky_steps():
    r = recipes.remember("카톡 보내", [{"type": "click", "ax": 1, "ay": 2, "risk": "none"},
                                     {"type": "key", "keys": ["enter"], "risk": "irreversible", "label": "보내기"}])
    asked = []
    ok, done, why = recipes.replay(r, lambda q: asked.append(q) or False)
    assert not ok and len(done) == 1 and asked and len(clicks()) == 1
    ok, done, _ = recipes.replay(r, lambda q: True)
    assert ok and len(done) == 2


def test_forget_phrases_parse():
    assert parse("그거 잊어").kind == "recipe_forget"
    assert parse("방금 거 잊어버려").params == {"phrase": None}
    assert parse("기억한 거 다 지워").params == {"all": True}
    assert parse("예약 허용 켜줘").params == {"on": True}
    assert parse("예약 허용 꺼 줘").params == {"on": False}
    assert parse("화면 보고 네이버에서 날씨 눌러줘").kind == "computer"
    assert parse("결제는 내가 직접 할게").kind == "chat"


def test_brain_tag_computer():
    state = {"action": "none"}
    out = list(_tagged_sentences(iter(["@comp", "uter 화면 보면서 해 볼게요."]), state))
    assert state["action"] == "computer" and out == ["화면 보면서 해 볼게요."]


# ---------------------------------------------------------------- 비서에 연결
def _assistant(monkeypatch, steps, routes=("claude_pro",)):
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    monkeypatch.setattr(ca, "routes", lambda settings: list(routes))
    monkeypatch.setattr(ca, "ask_model", fake_model(steps))
    return a


def _wait(a):
    end = time.time() + 5
    while time.time() < end and (a.agent or [t for t in threading.enumerate()
                                             if t.name in ("computer-agent", "recipe")]):
        time.sleep(0.02)


def test_assistant_runs_agent_and_remembers(monkeypatch):
    a = _assistant(monkeypatch, [{"type": "click", "x": 728, "y": 409, "label": "날씨", "risk": "none"},
                                 {"type": "done", "risk": "none", "summary": "날씨를 열었어요."}])
    a.handle_text("화면 보고 네이버 날씨 눌러줘", follow_up=False)
    _wait(a)
    assert a.said[0] == "화면 보면서 해 볼게요."
    assert "날씨를 열었어요. 다음부터는 바로 할게요." in a.said
    assert recipes.match("화면 보고 네이버 날씨 눌러줘")
    # 두 번째는 기억한 순서로 바로 (그 뒤 AI 가 한 번 보고 done)
    actions.performed.clear()
    monkeypatch.setattr(ca, "ask_model", fake_model([{"type": "done", "risk": "none", "summary": "됐어요."}]))
    a.handle_text("화면 보고 네이버 날씨 눌러줘", follow_up=False)
    _wait(a)
    assert len(clicks()) == 1 and a.said[-1] == "됐어요."
    assert recipes.load()[0]["used"] == 1
    # 잊기
    a.handle_text("그거 잊어", follow_up=False)
    assert recipes.load() == [] and "잊었어요" in a.said[-1]


def test_assistant_stop_word_during_agent(monkeypatch):
    a = _assistant(monkeypatch, [])
    gate = threading.Event()

    def slow(settings, goal, shot, history, fg, hint, **kw):
        gate.wait(2)
        return {"type": "click", "x": 1, "y": 1, "label": "x", "risk": "none"}, "fake"
    monkeypatch.setattr(ca, "ask_model", slow)
    a.handle_text("화면 보고 뭔가 눌러줘", follow_up=False)
    assert a.agent
    from audio import Segment
    a._agent_segment(Segment(text="그만", audio=b"", started=0, ended=0, voice_end=0))
    gate.set()
    _wait(a)
    assert "멈출게요." in a.said and not clicks()


def test_gemini_asks_once_before_sending_screens(monkeypatch):
    a = _assistant(monkeypatch, [{"type": "done", "risk": "none", "summary": "끝났어요."}], routes=("gemini",))
    a.settings["control_gemini_ok"] = None
    a.handle_text("화면 보고 설정 눌러줘", follow_up=False)
    assert a.pending and a.pending["type"] == "screen_ai_ok" and "Gemini" in a.said[-1]
    a.handle_text("응", follow_up=True)
    _wait(a)
    assert a.settings["control_gemini_ok"] is True and "끝났어요." in a.said


def test_booking_toggle_by_voice(monkeypatch):
    a = _assistant(monkeypatch, [])
    a.handle_text("예약 허용 켜줘", follow_up=False)
    assert a.settings["allow_booking"] is True
    a.handle_text("예약 허용 꺼줘", follow_up=False)
    assert a.settings["allow_booking"] is False and load_settings()["allow_booking"] is False


def test_control_switch_off(monkeypatch):
    a = _assistant(monkeypatch, [])
    a.settings["computer_control"] = False
    a.handle_text("화면 보고 설정 눌러줘", follow_up=False)
    assert "꺼져 있어요" in a.said[-1] and not a.agent
