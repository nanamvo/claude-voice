"""두 번째 받아쓰기 + '~만' 범위 말 (.131).

Deepgram 은 대안 받아쓰기를 주지 않음(공식 문서) -> PC 안 Vosk 가 들은 모양을 두 번째 후보로 씀(추가 비용·밖으로
보내는 것 없음). 1등이 모르는 이름이어도 2등이 아는 이름이면 한 번 묻고 배우고, 두 받아쓰기가 같은 이름을
가리키면 묻지 않음. '네'로 들었는데 2등이 '보내지 마·잠깐'이면 보내지 않고 다시 물음.

오류 종류 '~만' (12/16 실제 '잘못 틀어진 것만 닫아줘'의 같은 종류): '크롬만 꺼', '그거 하나만 꺼', '유튜브 창 하나만
꺼'에서 '만'·'하나만'이 이름에 붙어 엉뚱한 창을 찾음. '크롬만 빼고 다 꺼'는 크롬을 닫을 수 있었음(정반대)."""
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

import live_vocab  # noqa: E402
import refers  # noqa: E402
from commands import parse  # noqa: E402


@pytest.mark.parametrize("s,name", [("크롬만 꺼", "크롬"), ("유튜브만 닫아줘", "유튜브"), ("카톡만 열어", "카톡"),
                                    ("크롬 하나만 닫아", "크롬"), ("유튜브 창 하나만 꺼", "유튜브")])
def test_only_not_in_name(s, name):
    i = parse(s)
    assert i.params.get("name") == name, (s, i)


@pytest.mark.parametrize("s", ["그것만 꺼줘", "그거 하나만 꺼", "저거만 꺼"])
def test_ref_only_goes_to_last_target(s):
    i = parse(s)
    assert i.kind == "chat" or refers.ref_only(i.params.get("name", "")), (s, i)
    assert "만" not in str(i.params)


@pytest.mark.parametrize("s", ["크롬만 빼고 다 꺼", "유튜브 빼고 다 닫아", "지금 거만 남기고 다 꺼", "카톡 말고 나머지 다 꺼"])
def test_except_all_never_closes_the_kept_one(s):
    assert parse(s).kind not in ("close_app", "close_recent", "window"), s


@pytest.mark.parametrize("s,kind", [("그만 틀어", None), ("볼륨 조금만 줄여", "volume"), ("10초만 앞으로", "yt_key"),
                                    ("잠깐만", "hush"), ("만화 틀어줘", None)])
def test_only_words_kept_elsewhere(s, kind):
    i = parse(s)
    if kind:
        assert i.kind == kind, (s, i)
    assert "만화" in str(i.params) or s != "만화 틀어줘"


# ---------------------------------------------------------------- 12/16 실제 실패 다시 돌리기
def test_real_1216_wrong_one_only():
    assert parse("잘못 틀어진 것만 닫아줘").kind == "close_recent"
    assert parse("잘못 틀어진 거만 꺼줘").kind == "close_recent"


def test_real_1216_youtube_app_reused():
    i = parse("유튜브 앱 틀어줘")
    assert i.kind == "switch_window" and i.params["name"] == "유튜브"


def test_real_1216_name_snaps_when_known():
    r = live_vocab.snap("윤관홍", ["윤가놈", "더지랜드"])
    assert r and r["name"] == "윤가놈"


# ---------------------------------------------------------------- 두 번째 받아쓰기
from test_flow import DraftBrain, make, seg  # noqa: E402


def _a(monkeypatch, names):
    a = make()
    monkeypatch.setattr(a, "_names_for_snap", lambda: list(names))
    return a


def test_second_hyp_rescues_unknown_first(monkeypatch):
    a = _a(monkeypatch, ["윤가놈"])
    a._alt_heard = (time.time(), "윤가 놈 틀어줘")
    out = a._snap_or_ask("youtube", {"query": "이유가 놈"}, "query", "이유가 놈 틀어줘")
    assert out is None and a.pending["type"] == "name_confirm" and a.pending["name"] == "윤가놈"
    assert "윤가놈" in a.said[-1]


def test_both_hyps_agree_no_question(monkeypatch):
    a = _a(monkeypatch, ["윤가놈"])
    monkeypatch.setattr(a, "_snap_name", lambda q: {"text": "윤가놈", "heard": q, "name": "윤가놈", "score": 0.8,
                                                     "sure": False} if q else None)
    a._alt_heard = (time.time(), "윤가 롬 틀어줘")
    out = a._snap_or_ask("youtube", {"query": "윤관 홈"}, "query", "윤관 홈 틀어줘")
    assert out and out["query"] == "윤가놈" and not a.pending


def test_no_second_hyp_same_as_before(monkeypatch):
    a = _a(monkeypatch, ["윤가놈"])
    a._alt_heard = (0.0, "")
    out = a._snap_or_ask("youtube", {"query": "이유가 놈"}, "query", "이유가 놈 틀어줘")
    assert out == {"query": "이유가 놈"}


def _kakao():
    import kakao
    kakao.sent_log.clear()
    a = make()
    a.brain = DraftBrain()
    a.settings["kakao_names"] = {"민수": "김민수"}
    a.handle_segment(seg("클로드 민수한테 카톡으로 오늘 늦는다고 보내줘"))
    assert a.pending and a.pending["type"] == "kakao_confirm"
    return a, kakao


def test_kakao_yes_but_second_hyp_says_no(monkeypatch):
    a, kakao = _kakao()
    a._alt_heard = (time.time(), "보내지 마")
    assert a._handle_pending("응 보내 줘")
    assert kakao.sent_log == [] and a.pending and "한 번만 더" in a.said[-1]


def test_kakao_yes_and_second_hyp_agrees(monkeypatch):
    a, kakao = _kakao()
    a._alt_heard = (time.time(), "응 보내줘")
    assert a._handle_pending("응 보내 줘")
    assert kakao.sent_log == [("김민수", "나 오늘 좀 늦어")]


def test_confirm_yes_but_second_hyp_hold(monkeypatch):
    a = _a(monkeypatch, ["윤가놈"])
    from commands import Intent
    a._alt_heard = (time.time(), "어 잠깐만")
    k, _ = a._confirm_kind("응 맞아", Intent("youtube", {"query": "윤가놈"}), "query")
    assert k == "unsure"
