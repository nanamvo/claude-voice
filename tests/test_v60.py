"""v.60: 2026-12-14 새벽 지훈님이 실제로 말했는데 못 알아들은 문장들 + 유튜브 앱 창 재생."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import actions  # noqa: E402
import commands  # noqa: E402
import correct  # noqa: E402
import intent_ai  # noqa: E402
import notify  # noqa: E402
import pc_commands  # noqa: E402
from text_utils import correction_rest, liaison, normalize, sound_key  # noqa: E402


def _parse(t):
    return commands.parse(correct.local_fix(t, []))


# ---- 실제 실패 문장 (매 업데이트마다 그날 실패한 문장을 여기 더함)
def test_close_with_filler_words():
    for t in ("그 에이에스. 지금 핑거 저거 크롬은 꺼 줘", "저거 크롬 꺼 줘", "아니 크롬 꺼 줘", "크롬 창은 닫아"):
        i = _parse(t)
        assert i.kind == "close_app" and i.params["name"] == "크롬", (t, i)


def test_youtube_app_with_title_plays():
    for t in ("유튜브 앱에서 님도 하셈 부거 나옴 틀어 줘", "유뷰브 앱에서 님도 하셈 북어나옴 영상 들어줘."):
        i = _parse(t)
        assert i.kind == "youtube" and i.params["play"] is True, (t, i)
        assert "님도 하셈" in i.params["query"]


def test_window_requests_still_switch():
    for t in ("유튜브 앱 창 위로 올려줘", "창 말고 유튜브 앱", "지금 재생 중인 유튜브 말이야"):
        assert _parse(t).kind == "switch_window", t


def test_complaints_go_to_ai_not_sure():
    for t in ("나는 유튜브 앱에서 틀어 달라고 했는데 왜 크롬에서 틀어", "아니, 크롬 창은 닫고 유튜브 앱에서 틀어달라고.",
              "크롬 창은 닫고 유튜브 앱에서 틀어달라고. 그리고"):
        i = _parse(t)
        assert not commands.is_sure(t, i), t


def test_correction_after_question_is_new_command():
    assert correction_rest("아니, 크롬 창은 닫고 유튜브 앱에서 틀어달라고.") == "크롬 창은 닫고 유튜브 앱에서 틀어달라고"
    assert correction_rest("아니") == ""
    assert correction_rest("아니요") == ""
    assert correction_rest("네 맞아") == ""


# ---- 소리 나는 대로 비교 ('부거 나옴' 을 '북어나옴' 으로 받아씀)
def test_liaison():
    assert liaison("북어나옴") == "부거나옴"
    assert liaison("닭이") == "달기"
    assert sound_key("님도 하셈 부거 나옴") == sound_key("님도 하셈 북어나옴")


def test_search_variants_and_pick():
    assert actions.search_variants("님도 하셈 북어나옴") == ["님도 하셈 북어나옴", "님도 하셈 부거나옴"]
    assert actions.search_variants("아이유 밤편지") == ["아이유 밤편지"]
    res = [("aaaaaaaaaaa", "[백종원] 북어국 끓이는 법 황태해장국"), ("N0lf4nMvTUA", "님도 하셈 부거 나옴|트리즈 헤이트 유")]
    assert actions.pick_youtube_video("님도 하셈 북어나옴", res) == "N0lf4nMvTUA"


# ---- 유튜브 앱 바로가기 찾기 (v.59 는 없는 e.path 를 써서 늘 크롬으로 열렸음)
def test_youtube_app_cmd_uses_target(monkeypatch):
    import app_finder
    monkeypatch.setattr(actions, "IS_WIN", True)
    monkeypatch.setattr(actions, "_yt_app_checked", 0.0)
    lnk = r"C:\Users\x\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Chrome 앱\YouTube.lnk"
    monkeypatch.setattr(app_finder, "scan_shortcuts", lambda: [app_finder.Entry("YouTube", lnk, "start")])
    seen = []

    def fake_read(p):
        seen.append(p)
        return (r"C:\Program Files\Google\Chrome\Application\chrome_proxy.exe",
                "--profile-directory=Default --app-id=agimnkijcaahngcdmfeangaknmldooml")
    monkeypatch.setattr(actions, "_read_lnk", fake_read)
    cmd = actions.youtube_app_cmd()
    assert seen == [lnk]
    assert cmd and cmd[0].endswith("chrome_proxy.exe") and "--app-id=agimnkijcaahngcdmfeangaknmldooml" in cmd


def test_ai_names_cleaned():
    got = intent_ai.to_intents([("switch_window", {"name": "유튜브 (chrome 웹앱 창)"}),
                                ("close_app", {"name": "저거 크롬"})], "x")
    flat = repr(got)
    assert "chrome 웹앱" not in flat and "저거" not in flat, flat


# ---- 알림은 카톡만 (지훈 2026-12-15)
def test_notify_kakao_only_by_default():
    import json
    d = json.load(open(os.path.join(os.path.dirname(__file__), "..", "config", "settings.default.json"), encoding="utf-8"))
    assert d["notify_apps"] == "카카오톡"
    s = {"notify_enabled": True, "notify_apps": d["notify_apps"]}
    assert notify.wanted(s, "카카오톡")
    assert not notify.wanted(s, "디스코드")
    assert not notify.wanted(s, "Microsoft Edge")
