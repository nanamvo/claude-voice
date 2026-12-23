"""짧은 끼어들기 말 나누기 (.127).

오류 종류: 앞에 '어'·'응'·'네'가 붙은 짧은 말을 '네'로 받음 -> '어 잠깐만', '응 보내지 마', '어 됐어'에도
카톡·메일을 보내거나 확인을 끝내 버림. 이제 기다림(잠깐·이따·아직) / 취소(됐어·그만·하지 마·필요 없어) /
네 / 아니로 나눔. 말 끝 판단도 끝맺은 꼴('볼륨 줄여', '괜찮아')은 덜 기다리고, 이어지는 꼴('카톡에',
'유튜브 열고', '켜면')은 더 기다림."""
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

import audio  # noqa: E402
import confirm_reply  # noqa: E402
from commands import parse  # noqa: E402
from text_utils import is_hold, is_no, is_yes, wants_send  # noqa: E402

HOLD = ["어 잠깐만", "응 잠깐", "네 잠시만요", "응 근데 잠깐", "어어 기다려", "응 이따가", "응 잠깐만 기다려", "아직",
        "좀 이따", "나중에", "잠깐만"]
NEG = ["응 보내지 마", "보내지 마", "아직 보내지 마", "보내지 말고", "어 됐어", "아냐 됐어", "됐어 됐어", "응 안 돼",
       "필요 없어", "하지 마", "그만 그만", "아 됐다"]
YES = ["응", "어 그래", "네 보내 줘", "응 보내", "어 그래 보내줘", "보내 줘", "네네", "맞아"]


@pytest.mark.parametrize("s", HOLD + NEG)
def test_not_yes(s):
    assert not is_yes(s), s
    assert not wants_send(s), s


@pytest.mark.parametrize("s", NEG)
def test_neg_is_no(s):
    assert is_no(s), s


@pytest.mark.parametrize("s", HOLD)
def test_hold(s):
    assert is_hold(s), s


@pytest.mark.parametrize("s", YES)
def test_yes_still_yes(s):
    assert is_yes(s) or wants_send(s), s
    assert not is_hold(s)


def _cmd(t):
    return parse(t).kind


@pytest.mark.parametrize("s,want", [
    ("어 잠깐만", "hold"), ("응 잠깐", "hold"), ("아니 잠깐만", "hold"), ("잠깐만", "hold"), ("이따가", "hold"),
    ("아냐 됐어", "cancel"), ("어 됐어", "cancel"), ("그만 그만", "cancel"), ("아 됐다", "cancel"),
    ("됐어 됐어", "cancel"), ("필요 없어", "cancel"), ("쉿", "cancel"),
    ("응", "yes"), ("네", "yes"), ("응 그래", "yes"), ("아니", "no"), ("아니 아니", "no"),
    ("아니 윤가놈", "fix"), ("어 볼륨 줄여", "new")])
def test_confirm_classes(s, want):
    assert confirm_reply.classify(s, _cmd)[0] == want, s


@pytest.mark.parametrize("s", ["아니 잠깐만", "아냐 됐어", "어 됐어", "아니 됐어", "그만해 그만해", "됐어 됐어"])
def test_interjections_hush(s):
    assert parse(s).kind == "hush", s


@pytest.mark.parametrize("s,kind", [("멈춰", "media"), ("스톱", "media"), ("아니 크롬 열어", "open_app"),
                                    ("됐어 유튜브 꺼줘", "close_app"), ("이따가", "chat")])
def test_commands_not_swallowed(s, kind):
    assert parse(s).kind == kind, s


# ---------------------------------------------------------------- 실제 확인 흐름 (카톡·메일)
from test_flow import DraftBrain, make, seg  # noqa: E402


def _kakao_pending():
    import kakao
    kakao.sent_log.clear()
    a = make()
    a.brain = DraftBrain()
    a.settings["kakao_names"] = {"민수": "김민수"}
    a.handle_segment(seg("클로드 민수한테 카톡으로 오늘 늦는다고 보내줘"))
    assert a.pending and a.pending["type"] == "kakao_confirm"
    return a, kakao


@pytest.mark.parametrize("ans", ["응 보내지 마", "아직 보내지 마", "어 됐어", "보내지 말고"])
def test_kakao_not_sent_on_negative(ans):
    a, kakao = _kakao_pending()
    a.handle_segment(seg(ans))
    assert kakao.sent_log == []


def test_kakao_hold_then_send():
    a, kakao = _kakao_pending()
    a.handle_segment(seg("어 잠깐만"))
    assert kakao.sent_log == [] and a.pending and a.pending["type"] == "kakao_confirm"
    assert "기다릴게요" in a.said[-1]
    a.handle_segment(seg("응 보내 줘"))
    assert kakao.sent_log == [("김민수", "나 오늘 좀 늦어")]


def test_kakao_yes_still_sends():
    a, kakao = _kakao_pending()
    a.handle_segment(seg("어 그래 보내줘"))
    assert kakao.sent_log == [("김민수", "나 오늘 좀 늦어")]


def test_update_apply_not_on_later():
    a = make()
    a.pending = {"type": "update_apply", "version": "x"}
    called = []
    a.request_update_restart = lambda: called.append(1)
    a.handle_segment(seg("지금 말고 나중에"))
    assert called == []


# ---------------------------------------------------------------- 말 끝 기다림
@pytest.mark.parametrize("s", ["볼륨 줄여", "유튜브 꺼 줘", "괜찮아", "알았어", "다음", "응", "이거 뭐야", "싫어"])
def test_finished_waits_less(s):
    assert audio.turn_wait(s, 0.8, 1.4) < 0.8, s
    assert audio.turn_wait(s, 0.8, 1.4) >= 0.62


@pytest.mark.parametrize("s", ["카톡에", "유튜브 열고", "틀어주고", "크롬 켜면", "보는데", "그래서", "유튜브 그", "음", "볼륨 좀",
                               "아니 그게 아니라"])
def test_unfinished_waits_more(s):
    assert audio.turn_wait(s, 0.8, 1.4) == 1.4, s


@pytest.mark.parametrize("s", ["10초 앞으로", "크롬 창 위로", "최고"])
def test_plain_wait(s):
    assert audio.turn_wait(s, 0.8, 1.4) == 0.8, s


def test_finished_words_ending_in_a_or_eo_not_fillers():
    for s in ["괜찮아", "알았어", "싫어", "필요 없어"]:
        assert not audio.wants_more(s) and not audio.dangling(s), s
