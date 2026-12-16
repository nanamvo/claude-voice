"""v.91: 실수를 예시 하나가 아니라 종류째로 고침 (지훈 2026-12-16 "그 하나만 고치면 의미가 없잖아").
1) 이름: 들은 말이 아는 이름(가르친 이름·화면·검색 결과)과 소리가 비슷하면 그 이름으로, 애매하면 되물음
2) 창: 이미 떠 있는 유튜브/앱 창을 다시 씀, 닫기는 딱 하나만 (여럿이면 되물음)
3) 고쳐 말하기·'아니'에서 저절로 배움
4) 들은 말 기록 ('방금 잘못 들었어')
5) Deepgram 이 한 번 늦어도 몇 분씩 PC 받아쓰기로 빠지지 않음 (test_voice_learn_deepgram 에서)
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402

import actions  # noqa: E402
import heard_log  # noqa: E402
import live_vocab as lv  # noqa: E402
import win_track  # noqa: E402
import winctl  # noqa: E402
from tests_helpers_flow import make, seg  # noqa: E402

W = winctl.Win

CREATORS = ["윤가놈", "침착맨", "곽튜브", "빠니보틀", "쯔양", "히밥", "풍월량", "우왁굳", "김계란", "피식대학",
            "슈카월드", "침펄", "릴파", "주르르", "보겸", "대도서관", "한동숙", "김블루", "랄로", "궤도",
            "장삐쭈", "도티", "잠뜰", "악어"]

# 실제로 나올 법하게 잘못 들은 말 (받침 바뀜, 된소리·거센소리, 비슷한 모음, ㅎ 약해짐)
MISHEARD = {
    "윤가놈": ["윤관홍", "윤가농", "윤간홈", "윤가넘"], "침착맨": ["침창맨", "친착맨"],
    "곽튜브": ["곽투브", "광튜브", "곽튜부"], "빠니보틀": ["바니보틀", "빠니보들", "파니보틀"],
    "풍월량": ["풍월양", "풍얼량"], "우왁굳": ["우왁굿", "우와굳"], "김계란": ["김게란", "김개란"],
    "피식대학": ["피시대학", "피식대악"], "슈카월드": ["수카월드", "슈카워드"], "주르르": ["주르루", "주루르"],
    "대도서관": ["대도서간", "데도서관"], "한동숙": ["한동국", "안동숙"], "김블루": ["김불루"],
    "장삐쭈": ["장비쭈", "장삐추"], "궤도": ["괴도"], "악어": ["아거"],
}
# 짧은(두 글자) 이름은 틀리면 큰일이라 고치지 않고 되물음
ASK_SHORT = {"쯔양": ["츠양"], "히밥": ["히방", "이밥"], "침펄": ["침벌", "친펄"], "릴파": ["릴바", "닐파"],
             "보겸": ["보견"], "랄로": ["랄러"], "도티": ["토티"]}
# 이름이 아닌 보통 말은 절대 이름으로 바꾸지 않음
PLAIN = ["고양이 영상 틀어줘", "먹방 틀어줘", "뉴스 틀어줘", "노래 틀어줘", "잔잔한 음악", "날씨 알려줘",
         "운동 영상", "요리 영상", "공부할 때 듣는 음악", "게임 영상", "주식 뉴스", "강아지", "도시락", "대학 강의",
         "잠들 때 듣는 음악 틀어줘", "날로 먹는 요리", "대도시 야경", "김밥 만들기", "김치찌개 레시피",
         "침대 추천", "잠실 야구", "피식 웃긴 영상", "릴스 영상", "궤도 운동 설명 영상", "한동안 듣던 노래"]
CONTEXTS = ["{} 영상 틀어줘", "{} 최신 영상", "{} 방송 보여줘", "{}"]


@pytest.fixture(autouse=True)
def _clean():
    for f in ("names.json", "names_no.json", "heard_log.json", "corrections.json"):
        try:
            (lv.data_dir() / f).unlink()
        except OSError:
            pass
    heard_log.reset_cache()
    lv._screen.update(at=0.0, names=[])
    win_track.clear()
    actions.last_channels = []
    winctl.FAKE_WINDOWS = None
    yield
    winctl.FAKE_WINDOWS = None
    win_track.clear()


# ---------------------------------------------------------------- 1) 이름

@pytest.mark.parametrize("name,heard,ctx", [(n, h, c) for n, hs in MISHEARD.items() for h in hs for c in CONTEXTS])
def test_misheard_name_snaps_back(name, heard, ctx):
    r = lv.snap(ctx.format(heard), CREATORS)
    assert r and r["name"] == name and r["sure"], (heard, r)
    assert name in r["text"] and heard not in r["text"]


@pytest.mark.parametrize("name,heard", [(n, h) for n, hs in ASK_SHORT.items() for h in hs])
def test_short_name_asks_instead_of_guessing(name, heard):
    r = lv.snap(f"{heard} 영상 틀어줘", CREATORS)
    assert r and r["name"] == name and not r["sure"]


@pytest.mark.parametrize("text", PLAIN)
def test_plain_words_never_become_names(text):
    r = lv.snap(text, CREATORS)
    assert r is None or not r["sure"], r


def test_right_name_is_left_alone():
    for n in CREATORS:
        assert lv.snap(f"{n} 영상 틀어줘", CREATORS) is None


@pytest.mark.parametrize("say,name", [
    ("윤가놈 기억해", "윤가놈"), ("윤가놈은 유튜버야 기억해 둬", "윤가놈"), ("곽튜브라는 이름 외워", "곽튜브"),
    ("이름 빠니보틀 기억해 줘", "빠니보틀"), ("침착맨 외워 둬", "침착맨"), ("슈카월드 기억해줘", "슈카월드"),
])
def test_teach_requests(say, name):
    assert lv.teach_request(say) == name


@pytest.mark.parametrize("say", ["내일 회의 3시인 거 기억해", "우유 사야 하는 거 기억해 둬", "다음 주 월요일 약속 기억해"])
def test_teach_request_ignores_memos(say):
    assert lv.teach_request(say) is None


def test_teach_by_voice_then_snap_in_assistant(monkeypatch):
    a = make()
    a.handle_segment(seg("클로드 윤가놈 기억해"))
    assert "윤가놈" in a.said[-1] and "윤가놈" in lv.taught()
    monkeypatch.setattr(actions, "youtube", lambda q, play=False, hints=None: actions.performed.append(("yt", q)) or True)
    a.handle_segment(seg("클로드 윤관홍 영상 틀어줘"))
    assert ("yt", "윤가놈 영상") in actions.performed or any(x[0] == "yt" and "윤가놈" in x[1] for x in actions.performed)


def test_screen_and_search_names_are_used_without_teaching(monkeypatch):
    # 검색 결과에서 본 채널 이름도 이름 후보 (가르치지 않아도)
    actions.last_channels = ["윤가놈"]
    a = make()
    monkeypatch.setattr(actions, "youtube", lambda q, play=False, hints=None: actions.performed.append(("yt", q)) or True)
    a.handle_segment(seg("클로드 윤가농 영상 틀어줘"))
    assert any(x[0] == "yt" and "윤가놈" in x[1] for x in actions.performed)


def test_unsure_name_asks_and_yes_teaches(monkeypatch):
    actions.last_channels = ["릴파"]
    a = make()
    monkeypatch.setattr(actions, "youtube", lambda q, play=False, hints=None: actions.performed.append(("yt", q)) or True)
    a.handle_segment(seg("클로드 릴바 영상 틀어줘"))
    assert a.said[-1] == "'릴파' 말씀이세요?" and not any(x[0] == "yt" for x in actions.performed)
    a.handle_segment(seg("응 맞아"))
    assert any(x[0] == "yt" and "릴파" in x[1] for x in actions.performed)
    assert "릴파" in lv.taught()


def test_unsure_name_no_plays_what_was_said_and_never_asks_again(monkeypatch):
    actions.last_channels = ["릴파"]
    a = make()
    monkeypatch.setattr(actions, "youtube", lambda q, play=False, hints=None: actions.performed.append(("yt", q)) or True)
    a.handle_segment(seg("클로드 릴바 영상 틀어줘"))
    a.handle_segment(seg("아니"))
    assert any(x[0] == "yt" and "릴바" in x[1] for x in actions.performed), (a.said, actions.performed)
    assert ("릴바", "릴파") in lv.rejected()
    assert lv.snap("릴바 영상 틀어줘", ["릴파"]) is None


def test_unsure_name_correction_teaches_the_right_one(monkeypatch):
    actions.last_channels = ["릴파"]
    a = make()
    monkeypatch.setattr(actions, "youtube", lambda q, play=False, hints=None: actions.performed.append(("yt", q)) or True)
    a.handle_segment(seg("클로드 릴바 영상 틀어줘"))
    a.handle_segment(seg("아니 릴바라고"))
    assert any(x[0] == "yt" and "릴바" in x[1] for x in actions.performed)
    assert "릴바" in lv.taught()


def test_search_also_snaps_names(monkeypatch):
    actions.last_channels = ["곽튜브"]
    a = make()
    seen = []
    monkeypatch.setattr(actions, "web_search", lambda q, engine="google": seen.append(q))
    a.handle_segment(seg("클로드 곽투브 검색해줘"))
    assert seen and "곽튜브" in seen[-1]


# ---------------------------------------------------------------- 2) 창

def test_youtube_reuses_open_chrome_tab():
    winctl.FAKE_WINDOWS = [W(1, "윤가놈 - 브이로그 - YouTube - Chrome", "chrome.exe")]
    actions.performed.clear()
    actions.open_youtube("https://www.youtube.com/watch?v=abc", "다른 영상")
    assert any(x[0] == "yt_reuse_tab" for x in actions.performed)
    assert not any(x[0] == "open_url" for x in actions.performed)


def test_youtube_reuses_app_window_with_search():
    winctl.FAKE_WINDOWS = [W(1, "윤가놈 - 브이로그 - YouTube", "chrome.exe")]
    actions.performed.clear()
    got = []
    old = actions.on_app_search
    actions.on_app_search = lambda text, w: got.append(text)
    try:
        actions.open_youtube("https://www.youtube.com/watch?v=abc", "새 영상 제목")
    finally:
        actions.on_app_search = old
    kinds = [x[0] for x in actions.performed]
    assert "yt_reuse_search" in kinds and "open_url" not in kinds and got == ["새 영상 제목"]


def test_youtube_opens_new_only_when_none_open():
    winctl.FAKE_WINDOWS = []
    actions.performed.clear()
    actions.open_youtube("https://www.youtube.com/watch?v=abc", "제목")
    assert actions.last_open_mode == "new"


def test_youtube_reuse_can_be_turned_off():
    winctl.FAKE_WINDOWS = [W(1, "윤가놈 - YouTube - Chrome", "chrome.exe")]
    actions.reuse_youtube_window = False
    try:
        actions.performed.clear()
        actions.open_youtube("https://www.youtube.com/watch?v=abc", "제목")
        assert not any(x[0].startswith("yt_reuse") for x in actions.performed)
    finally:
        actions.reuse_youtube_window = True


@pytest.mark.parametrize("say", ["메모장 켜줘", "메모장 열어줘", "메모장 실행해줘"])
def test_open_app_brings_existing_window_forward(say):
    winctl.FAKE_WINDOWS = [W(5, "제목 없음 - 메모장", "notepad.exe")]
    a = make()
    a.handle_segment(seg("클로드 " + say))
    assert "이미 켜져 있어서" in a.said[-1]
    assert not any(x[0] in ("launch", "open_app", "run") for x in actions.performed)


def test_open_app_new_window_when_asked():
    winctl.FAKE_WINDOWS = [W(5, "제목 없음 - 메모장", "notepad.exe")]
    a = make()
    a.handle_segment(seg("클로드 메모장 새 창으로 하나 더 켜줘"))
    assert "이미 켜져 있어서" not in a.said[-1]


def _two_youtubes(mine=2):
    winctl.FAKE_WINDOWS = [W(1, "윤가놈 - 브이로그 - YouTube - Chrome", "chrome.exe"),
                           W(2, "북엇국 끓이기 - YouTube - Chrome", "chrome.exe")]
    if mine:
        win_track.record(winctl.FAKE_WINDOWS[mine - 1], "youtube", "")


@pytest.mark.parametrize("say", ["잘못 틀어진 것만 닫아줘", "방금 연 거 닫아줘", "새로 뜬 창 하나만 꺼줘", "아까 연 유튜브 닫아",
                                 "잘못 튼 영상만 꺼줘", "방금 틀은 거 꺼", "엉뚱하게 열린 창 닫아줘", "새로 연 탭 닫아"])
def test_close_recent_closes_only_what_i_opened(say):
    _two_youtubes()
    a = make()
    a.handle_segment(seg("클로드 " + say))
    closed = [x for x in actions.performed if x[0] in ("win_close_tab", "win_close")]
    assert len(closed) == 1 and "북엇국" in closed[0][1], (say, actions.performed, a.said)
    assert "하나만" in a.said[-1]


def test_close_recent_without_record_asks_not_guess():
    _two_youtubes(mine=0)
    a = make()
    a.handle_segment(seg("클로드 잘못 틀어진 것만 닫아줘"))
    assert not any(x[0] in ("win_close_tab", "win_close") for x in actions.performed)
    assert a.pending and a.pending["type"] == "close_pick"


@pytest.mark.parametrize("say", ["유튜브 꺼줘", "유튜브 닫아", "유튜브 창 닫아줘"])
def test_ambiguous_close_asks(say):
    _two_youtubes()
    a = make()
    a.handle_segment(seg("클로드 " + say))
    assert not any(x[0] in ("win_close_tab", "win_close") for x in actions.performed)
    assert a.pending and a.pending["type"] == "close_pick"


@pytest.mark.parametrize("answer,expect", [("1번", "윤가놈"), ("첫 번째", "윤가놈"), ("2번", "북엇국"), ("두 번째", "북엇국"),
                                           ("방금 거", "북엇국"), ("북엇국", "북엇국"), ("윤가놈 거", "윤가놈")])
def test_pick_one_to_close(answer, expect):
    _two_youtubes()
    a = make()
    a.handle_segment(seg("클로드 유튜브 꺼줘"))
    a.handle_segment(seg(answer))
    closed = [x for x in actions.performed if x[0] in ("win_close_tab", "win_close")]
    assert len(closed) == 1 and expect in closed[0][1], (answer, actions.performed)


@pytest.mark.parametrize("answer", ["아니", "취소", "그냥 둬", "됐어"])
def test_pick_cancel_closes_nothing(answer):
    _two_youtubes()
    a = make()
    a.handle_segment(seg("클로드 유튜브 꺼줘"))
    a.handle_segment(seg(answer))
    assert not any(x[0] in ("win_close_tab", "win_close") for x in actions.performed)


@pytest.mark.parametrize("say", ["유튜브 다 꺼줘", "유튜브 전부 닫아", "유튜브 창 모두 꺼줘"])
def test_close_all_confirms_first(say):
    _two_youtubes()
    a = make()
    a.handle_segment(seg("클로드 " + say))
    assert not any(x[0] in ("win_close_tab", "win_close") for x in actions.performed)
    assert a.pending and a.pending["type"] == "close_many" and "2개" in a.said[-1]
    a.handle_segment(seg("응"))
    assert len([x for x in actions.performed if x[0] in ("win_close_tab", "win_close")]) == 2


def test_single_match_closes_directly():
    winctl.FAKE_WINDOWS = [W(1, "윤가놈 - 브이로그 - YouTube - Chrome", "chrome.exe"), W(3, "제목 없음 - 메모장", "notepad.exe")]
    a = make()
    a.handle_segment(seg("클로드 메모장 꺼줘"))
    closed = [x for x in actions.performed if x[0] in ("win_close_tab", "win_close")]
    assert len(closed) == 1 and "메모장" in closed[0][1]


# ---------------------------------------------------------------- 4) 들은 말 기록

def test_heard_log_and_misheard_report():
    a = make()
    a.handle_segment(seg("클로드 윤관홍 틀어줘"))
    assert heard_log.items() and heard_log.items()[-1]["raw"]
    a.handle_segment(seg("방금 잘못 들었어"))
    assert "다시 말씀해" in a.said[-1]
    a.handle_segment(seg("윤가놈 틀어줘"))
    rep = heard_log.report()
    assert "윤관홍" in rep and "윤가놈" in rep


def test_heard_log_off_keeps_nothing():
    a = make()
    a.settings["heard_log"] = False
    a.handle_segment(seg("클로드 볼륨 올려줘"))
    assert not heard_log.items()


def test_win_track_only_remembers_new_windows():
    winctl.FAKE_WINDOWS = [W(1, "a - YouTube - Chrome", "chrome.exe")]
    win_track.start("youtube x", wait=0)
    winctl.FAKE_WINDOWS = winctl.FAKE_WINDOWS + [W(2, "b - YouTube - Chrome", "chrome.exe")]
    win_track.poll()
    hw = [o.hwnd for o in win_track.opened()]
    assert hw == [2] and win_track.is_ours(2) and not win_track.is_ours(1)
