"""뒤에서 뒤집는 대답 + 최근 대화 흐름 (.129).

오류 종류 1: '응'으로 시작했다가 뒤에서 뒤집는 대답('어어 그거 말고', '응 맞아 아 아니다', '보내 말고 지워')을
'네'로 받거나 엉뚱한 이름으로 고침. 이제 마지막 뜻을 따르고, '아니 보내 줘'처럼 아니라고 했다가 하라고 끝나면
바로 하지 않고 한 번 더 물음.
오류 종류 2 (12/17 '친구랑 대화하는데 마구잡이로 반응'): 한 문장씩 따로 판정 -> 방금 옆 사람과 얘기하던
흐름이면 다음 짧은 말도 받지 않고, 부른 뒤 주고받던 중이면 사람끼리 대화 중에도 이어 받음."""
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import addressed  # noqa: E402
import confirm_reply  # noqa: E402
from commands import parse  # noqa: E402
from text_utils import answer_flow, flipped_to_yes, is_yes, wants_send  # noqa: E402

REVERSED_NO = ["어어 그거 말고", "응 맞아 아 아니다", "어 아니다", "응 보내 아니야", "네 아니 아니요", "응 그거 보내줘 아 아니다",
               "보내 말고 지워", "보내 아니 지워", "네네 됐어요", "응 근데 잠깐"]
FLIP_YES = ["아니 보내 줘", "아 아니다 보내", "보내지 마 아니 보내", "아니 그래 보내", "응 잠깐만 아 아니다 보내"]


@pytest.mark.parametrize("s", REVERSED_NO + FLIP_YES)
def test_mixed_never_sends_at_once(s):
    assert not is_yes(s) and not wants_send(s), s


@pytest.mark.parametrize("s", FLIP_YES)
def test_flip_to_yes_detected(s):
    assert flipped_to_yes(s), s


@pytest.mark.parametrize("s", REVERSED_NO + ["응", "보내 줘", "네 보내주세요"])
def test_not_flip(s):
    assert not flipped_to_yes(s), s


@pytest.mark.parametrize("s", ["응", "네 보내주세요", "어 그래 보내줘", "응 그래", "네네"])
def test_plain_yes_kept(s):
    assert is_yes(s) or wants_send(s), s


def _cmd(t):
    return parse(t).kind


@pytest.mark.parametrize("s,want", [
    ("응 맞아 아 아니다", "no"), ("어 아니다", "no"), ("어어 그거 말고", "no"), ("응 보내 아니야", "no"),
    ("응 근데 잠깐", "hold"), ("아니 맞아", "unsure"), ("응 맞아", "yes"), ("아니", "no"),
    ("응 그거 말고 윤가놈", "fix"), ("아니 그거 말고 윤가놈", "fix"), ("어 볼륨 줄여", "new")])
def test_confirm_last_intent(s, want):
    assert confirm_reply.classify(s, _cmd)[0] == want, s


def test_fix_name_after_yes_then_reverse():
    assert confirm_reply.classify("응 그거 말고 윤가놈", _cmd) == ("fix", "윤가놈")


def test_answer_flow_order():
    assert answer_flow("응 그거 보내줘 아 아니다")[0] == ["yes", "yes", "no"]
    assert answer_flow("보내지 마 아니 보내")[0][-1] == "yes"


# ---------------------------------------------------------------- 실제 확인 흐름
from test_flow import DraftBrain, make, seg  # noqa: E402


def _kakao():
    import kakao
    kakao.sent_log.clear()
    a = make()
    a.brain = DraftBrain()
    a.settings["kakao_names"] = {"민수": "김민수"}
    a.handle_segment(seg("클로드 민수한테 카톡으로 오늘 늦는다고 보내줘"))
    assert a.pending and a.pending["type"] == "kakao_confirm"
    return a, kakao


@pytest.mark.parametrize("ans", ["응 그거 보내줘 아 아니다", "어어 그거 말고", "보내 말고 지워", "응 보내 아니야"])
def test_kakao_reversed_not_sent(ans):
    a, kakao = _kakao()
    a.handle_segment(seg(ans))
    assert kakao.sent_log == []


def test_kakao_flip_asks_again_then_sends():
    a, kakao = _kakao()
    a.handle_segment(seg("아니 보내 줘"))
    assert kakao.sent_log == [] and a.pending and "한 번만 더" in a.said[-1]
    a.handle_segment(seg("응 보내 줘"))
    assert kakao.sent_log == [("김민수", "나 오늘 좀 늦어")]


def test_kakao_flip_then_no():
    a, kakao = _kakao()
    a.handle_segment(seg("아니 보내 줘"))
    a.handle_segment(seg("아니 됐어"))
    assert kakao.sent_log == []


# ---------------------------------------------------------------- 최근 8초 흐름
def _d(g, text, since=3.0, now=None, command=None):
    cmd = parse(text).kind != "chat" if command is None else command
    return g.decide(text, since, False, False, cmd, now=now)[0]


def test_side_flow_raises_bar_before_chatter_mode():
    g = addressed.Gate(None)
    now = time.time()
    g.note_other("야 그거 봤어?", now=now - 3)          # 방금 하나는 옆 사람 말로 판정 (아직 '사람끼리 대화 중'은 아님)
    assert not g.chatter(now)
    assert not _d(g, "응 대박", now=now)                   # 짧은 말이라도 이어 받지 않음
    assert not _d(g, "그거 어디서 봐?", now=now)
    assert _d(g, "볼륨 줄여", now=now)                     # 분명한 명령은 그대로
    assert _d(g, "그럼 내일은", now=now)                   # 비서에게 이어 하는 말


def test_side_flow_fades_after_8s():
    g = addressed.Gate(None)
    now = time.time()
    g.note_other("야 그거 봤어?", now=now - 9)
    assert g.flow(now) == ""
    assert _d(g, "내일 날씨는", now=now)


def test_without_side_flow_short_line_still_taken():
    g = addressed.Gate(None)
    assert _d(g, "내일 날씨는", now=time.time())


def test_mine_flow_in_chatter_mode_keeps_back_and_forth():
    g = addressed.Gate(None)
    now = time.time()
    g.chatter_until = now + 60
    g.called(now - 4)
    g.addressed_now(now - 2)
    assert g.flow(now) == "mine"
    assert _d(g, "그럼 내일은?", since=1.5, now=now)
    assert not _d(g, "ㅋㅋ 대박", since=1.5, now=now)


def test_chatter_mode_without_recent_call_still_closed():
    g = addressed.Gate(None)
    now = time.time()
    g.chatter_until = now + 60
    assert not _d(g, "그럼 내일은?", since=5.0, now=now)


def test_real_failure_friend_chat_sequence():
    """12/17 실제: 친구랑 얘기하는 동안 마구 반응 — 옆 사람 말이 이어지면 비서는 가만히."""
    g = addressed.Gate(None)
    now = time.time()
    lines = ["야 그거 봤어?", "아 진짜 웃기다", "걔가 뭐래", "응 대박", "그래서 어떻게 됐어"]
    took = []
    for i, ln in enumerate(lines):
        t = now + i * 2.5
        ok = _d(g, ln, since=2.0 + i * 2.5, now=t)
        took.append(ok)
        if not ok:
            g.note_other(ln, now=t)
    assert not any(took[1:]), took
