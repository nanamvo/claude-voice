"""v.68: 집 PC 가 서버에 붙어 있으면 메모·알림은 서버 기억으로 (휴대폰과 같게), 끊겨 있으면 PC 가 직접."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from commands import parse  # noqa: E402
from tests_helpers_flow import make  # noqa: E402


class FakeLink:
    def __init__(self, answer):
        self.answer, self.asked, self.server_pending, self.shared = answer, [], False, []

    def share_turn(self, who, text):
        self.shared.append((who, text))

    def ask(self, text):
        self.asked.append(text)
        if self.answer is None:
            return None
        if text == "알림 맞춰줘":
            self.server_pending = True
            return ["언제 알려 드릴까요?"]
        self.server_pending = False
        return self.answer


def test_memo_goes_to_server_and_pc_speaks_answer():
    a = make()
    a.link = FakeLink(["우유 사기, 기억해 둘게요."])
    a.run_intent(parse("메모해 우유 사기"), "메모해 우유 사기", False)
    assert a.link.asked == ["메모해 우유 사기"]
    assert a.said == ["우유 사기, 기억해 둘게요."]


def test_server_follow_up_question_continues_on_server():
    a = make()
    a.link = FakeLink(["10분 뒤에 알려 드릴게요."])
    a.handle_text("알림 맞춰줘", False)
    assert a.link.server_pending
    a.handle_text("10분 뒤에", True)
    assert a.link.asked == ["알림 맞춰줘", "10분 뒤에"]
    assert "10분 뒤에 알려 드릴게요." in a.said


def test_pc_commands_stay_on_pc_and_offline_falls_back():
    a = make()
    a.link = FakeLink(["안 불려야 함"])
    a.run_intent(parse("볼륨 키워"), "볼륨 키워", False)
    assert a.link.asked == []
    b = make()
    b.link = FakeLink(None)          # 서버에 못 붙음 → PC 가 직접 메모
    b.run_intent(parse("메모해 빵 사기"), "메모해 빵 사기", False)
    assert b.link.asked == ["메모해 빵 사기"] and b.said and "안 불려야" not in " ".join(b.said)


def test_schedule_question_is_not_history_recall():
    assert parse("오늘 일정 뭐야").kind != "recall"
    assert parse("어제 회의에서 본 거 다시 틀어줘").kind == "recall"


def test_pc_turns_shared_once():
    a = make()
    a.link = FakeLink(["우유 사기, 기억해 둘게요."])
    a.handle_text("볼륨 키워", False)
    assert ("user", "볼륨 키워") in a.link.shared
    a.link.shared.clear()
    a.handle_text("메모해 우유 사기", False)
    # 들은 말은 PC 가 보내고, 대답은 서버가 이미 기록 → 대답은 다시 안 보냄
    assert a.link.shared == [("user", "메모해 우유 사기")]
    a.settings["remember_history"] = False
    a.link.shared.clear()
    a.handle_text("볼륨 줄여", False)
    assert a.link.shared == []
