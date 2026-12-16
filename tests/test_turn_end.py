"""말 끝 짐작: 끝난 말이면 빨리, 이어질 말이면 더 기다림."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from turn_end import LONG, NORMAL, QUICK, hold_ms  # noqa: E402


def test_finished_requests_answer_fast():
    for t in ("유튜브 꺼 줘", "지금 몇 시야", "내일 날씨 어때?", "메모해 주세요", "음악 틀어", "됐어", "그만"):
        assert hold_ms(t) == QUICK, t


def test_trailing_connectives_wait_longer():
    for t in ("유튜브 틀어 주고 그리고", "근데 아까 그거", "내일 회의가 있는데", "롤 하면서", "그게 음",
              "점심 메뉴를", "어제 본 영상에서"):
        assert hold_ms(t) == LONG, t


def test_name_only_and_unknown():
    assert hold_ms("클로드") == 1200
    assert hold_ms("") == NORMAL
    assert hold_ms("오늘 진짜 피곤하다 진짜 너무 피곤") == NORMAL
    assert QUICK < NORMAL < LONG
