"""마이크 없이 문장을 넣어서 흐름 전체를 확인합니다."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["CLAUDE_VOICE_DATA"] = tempfile.mkdtemp()
os.environ["CLAUDE_VOICE_MODELS"] = tempfile.mkdtemp()
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import actions  # noqa: E402
import learned  # noqa: E402
from assistant import Assistant  # noqa: E402
from audio import Segment  # noqa: E402
from config import load_settings  # noqa: E402


class FakeBrain:
    available = True

    def __init__(self):
        self.calls = []

    def chat(self, text, follow_up):
        self.calls.append((text, follow_up))
        if "옆사람" in text:
            return {"speech": "", "action": "ignore"}
        if "파일 정리" in text:
            return {"speech": "새 명령으로 배워 둘까요?", "action": "propose_learn"}
        return {"speech": "대답이에요.", "action": "none"}

    def draft_command(self, request):
        return {"feasible": True, "name": "작업 모드", "triggers": ["작업 모드"],
                "actions": [{"type": "open_url", "value": "https://www.notion.so"}],
                "confirm_speech": "'작업 모드'라고 하시면 노션을 열게요. 저장할까요?"}

    def reset(self):
        pass


def make():
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    a.brain = FakeBrain()
    actions.performed.clear()
    return a


def seg(text):
    return Segment(text, b"", time.time(), time.time())


def test_wake_and_command_one_breath():
    a = make()
    a.handle_segment(seg("클로드 유튜브 켜줘"))
    assert ("open_url", "https://www.youtube.com/") in actions.performed
    assert a.awake  # 대화 이어듣기 상태


def test_ignore_without_wake():
    a = make()
    a.handle_segment(seg("유튜브 켜줘"))
    assert actions.performed == [] and not a.said


def test_wake_only_then_follow_up_and_end():
    a = make()
    a.handle_segment(seg("클로드"))
    assert a.said == ["네"] and a.awake
    a.handle_segment(seg("저장해줘"))
    assert ("hotkey", ("ctrl", "s")) in actions.performed
    a.handle_segment(seg("오케이 됐어"))
    assert not a.awake


def test_power_confirm():
    a = make()
    a.handle_segment(seg("클로드 컴퓨터 꺼줘"))
    assert ("power", "shutdown") not in actions.performed
    assert "끌까요" in a.said[-1]
    a.handle_segment(seg("응 꺼줘"))
    assert ("power", "shutdown") in actions.performed


def test_power_cancelled():
    a = make()
    a.handle_segment(seg("클로드 컴퓨터 꺼줘"))
    a.handle_segment(seg("아니"))
    assert ("power", "shutdown") not in actions.performed
    assert a.said[-1] == "취소했어요."


def test_chat_and_ignore():
    a = make()
    a.handle_segment(seg("클로드 파이썬이 뭐야"))
    assert a.brain.calls[-1] == ("파이썬이 뭐야", False)
    a.handle_segment(seg("옆사람한테 하는 말"))
    assert not a.awake


def test_propose_and_learn():
    a = make()
    a.handle_segment(seg("클로드 바탕화면 파일 정리해줘"))
    assert a.pending["type"] == "propose_learn"
    a.handle_segment(seg("응"))
    assert a.pending["type"] == "learn_confirm"
    a.handle_segment(seg("응 저장해"))
    assert any(c["name"] == "작업 모드" for c in learned.load())
    a.handle_segment(seg("작업 모드"))
    assert ("open_url", "https://www.notion.so") in actions.performed


def test_reminder():
    a = make()
    a.handle_segment(seg("클로드 오 분 뒤에 빨래 알려줘"))
    items = a.reminders.upcoming()
    assert items and items[-1]["label"] == "빨래"
    assert "알려 드릴게요" in a.said[-1]


def test_game_choose():
    a = make()
    a.settings["apps"] = [
        {"name": "마인크래프트", "aliases": ["마크"], "target": "C:/x/mc.exe", "type": "game"},
        {"name": "배그", "aliases": ["배틀그라운드"], "target": "steam://rungameid/578080", "type": "game"},
    ]
    a.handle_segment(seg("클로드 게임 켜줘"))
    assert a.pending["type"] == "game_choose"
    a.handle_segment(seg("마크"))
    assert ("launch", "C:/x/mc.exe") in actions.performed


def test_find_app_start_menu():
    index = [("google chrome", "C:/sm/Google Chrome.lnk"), ("kakaotalk", "C:/sm/KakaoTalk.lnk"),
             ("adobe photoshop 2025", "C:/sm/Adobe Photoshop 2025.lnk")]
    assert actions.find_app("크롬", [], index)[1].endswith("Chrome.lnk")
    assert actions.find_app("카톡", [], index)[1].endswith("KakaoTalk.lnk")
    assert actions.find_app("포토샵", [], index)[1].endswith("2025.lnk")
    assert actions.find_app("없는프로그램", [], index) is None


def test_open_site_and_app_fallback_to_site():
    a = make()
    actions.performed.clear()
    a.handle_segment(seg("클로드 네이버 열어 줘"))
    assert ("open_url", "https://www.naver.com") in actions.performed
    actions.performed.clear()
    a.handle_segment(seg("클로드 넷플릭스 켜 줘"))
    assert any(k == "open_url" and "netflix.com" in v for k, v, *_ in actions.performed) or \
        any(k == "launch" for k, *_ in actions.performed)


def test_gesture_debounce_and_actions():
    from vision import GestureDebounce
    d = GestureDebounce(hold=0.5, cooldown=1.5)
    assert d.feed("Open_Palm", 0.9, 0.0) is None
    assert d.feed("Open_Palm", 0.9, 0.3) is None
    assert d.feed("Open_Palm", 0.9, 0.6) == "stop"
    assert d.feed("Open_Palm", 0.9, 1.0) is None          # 쉬는 시간
    assert d.feed("Thumb_Up", 0.4, 3.0) is None           # 확신 낮음
    assert d.feed("None", 0.9, 3.1) is None
    a = make()
    actions.performed.clear()
    a.on_gesture("vol_up")
    assert any(k == "hotkey" and "volume_up" in str(rest) for k, *rest in actions.performed)
    a.on_gesture("wake")
    assert a.awake
    a.on_gesture("stop")
    assert not a.awake


class DraftBrain(FakeBrain):
    def draft_message(self, kind, to, topic):
        if kind == "kakao":
            return {"subject": "", "body": "나 오늘 좀 늦어"}
        return {"subject": "회의 자료", "body": "부장님, 안녕하세요. 내일 회의 자료 보내 드릴게요."}


def test_kakao_needs_spoken_confirm():
    import kakao
    kakao.sent_log.clear()
    a = make()
    a.brain = DraftBrain()
    a.settings["kakao_names"] = {"민수": "김민수"}
    a.handle_segment(seg("클로드 민수한테 카톡으로 오늘 늦는다고 보내줘"))
    assert a.pending and a.pending["type"] == "kakao_confirm" and a.pending["room"] == "김민수"
    assert kakao.sent_log == []                       # 확인 전에는 안 보냄
    assert "김민수" in a.said[-1] and "나 오늘 좀 늦어" in a.said[-1]
    a.handle_segment(seg("어 그래 보내줘"))
    assert kakao.sent_log == [("김민수", "나 오늘 좀 늦어")]


def test_kakao_cancel_and_timeout():
    import kakao
    kakao.sent_log.clear()
    a = make()
    a.brain = DraftBrain()
    a.handle_segment(seg("클로드 엄마한테 카톡으로 저녁 먹고 간다고 보내 줘"))
    a.handle_segment(seg("아니 취소해"))
    a.handle_segment(seg("클로드 엄마한테 카톡으로 저녁 먹고 간다고 보내 줘"))
    a.pending["until"] = time.time() - 1
    a.handle_segment(seg("보내 줘"))
    assert kakao.sent_log == []


def test_mail_draft_and_voice_send():
    a = make()
    a.brain = DraftBrain()
    a.settings["contacts"] = {"김부장": "boss@example.com"}
    actions.performed.clear()
    a.handle_segment(seg("클로드 김부장님께 내일 회의 자료 보낸다고 메일 써 줘"))
    url = [v for k, v, *_ in actions.performed if k == "open_url"][0]
    assert "mail.google.com" in url and "boss@example.com" in url and "view=cm" in url
    assert a.pending["type"] == "mail_confirm"
    actions._FAKE_TITLE[0] = "다른 프로그램"
    a.handle_segment(seg("보내 줘"))
    assert not any(k == "hotkey" for k, *_ in actions.performed)   # 메일 창이 앞에 없으면 안 누름
    actions._FAKE_TITLE[0] = "회의 자료 - Gmail"
    a.handle_segment(seg("응 보내 줘"))
    assert ("hotkey", ("ctrl", "enter")) in actions.performed
    actions._FAKE_TITLE[0] = ""


def test_mail_unknown_contact_leaves_to_empty():
    a = make()
    a.brain = DraftBrain()
    actions.performed.clear()
    a.handle_segment(seg("클로드 철수한테 메일 써 줘 내일 쉰다고"))
    url = [v for k, v, *_ in actions.performed if k == "open_url"][0]
    assert "to=&" in url and a.pending is None


def test_shop_opens_search_only():
    a = make()
    actions.performed.clear()
    a.handle_segment(seg("클로드 쿠팡에서 생수 찾아서 장바구니에 넣어줘"))
    url = [v for k, v, *_ in actions.performed if k == "open_url"][0]
    assert "coupang.com" in url and "%EC%83%9D%EC%88%98" in url


def test_voice_ui_mode():
    a = make()
    modes = []
    a.ui.set_mode = modes.append
    a.handle_segment(seg("클로드 팝업으로 빼줘"))
    a.handle_segment(seg("노치로 돌아가"))
    assert modes == ["popup", "notch"]
