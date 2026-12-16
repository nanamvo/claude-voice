"""v.73: 알림 골라 지우기 ('다섯 시 알람 지워'가 전부 지우던 일), '그만 틀어', '됐어 그만'."""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import reminders as rem  # noqa: E402
from commands import cancel_target, parse  # noqa: E402


def _fresh():
    r = rem.Reminders(lambda *a, **k: None)
    r.items = []
    return r


def test_five_oclock_does_not_mean_all():
    assert parse("다섯 시 알람 지워").params.get("all") is False
    assert parse("모든 알람 꺼").params == {"all": True}
    assert parse("알람 다 지워").params == {"all": True}
    assert cancel_target("알람 취소해") == {"all": False}


def test_cancel_by_time_label_and_day():
    r = _fresh()
    tom = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    r.add(tom.replace(hour=7), "기상", "reminder")
    r.add(tom.replace(hour=17), "회의", "reminder")
    r.add(datetime.now() + timedelta(minutes=3), "라면", "timer")
    assert r.cancel(at="05:00") == 1                                  # 오후 다섯 시 '회의'만
    assert sorted(i["label"] for i in r.items) == ["기상", "라면"]
    assert r.cancel(at="09:00") == 0 and len(r.items) == 2          # 없는 시각이면 아무것도 안 지움
    assert r.cancel(label="라면") == 1 and [i["label"] for i in r.items] == ["기상"]
    p = parse("내일 아침 알람 꺼").params
    assert r.cancel(p["all"], p.get("at", ""), p.get("label", ""), p.get("span")) == 1 and not r.items


def test_cancel_reply_words():
    assert rem.cancel_reply(0, {"say": "다섯 시"}) == "'다섯 시' 알림은 없어요. 그대로 뒀어요."
    assert rem.cancel_reply(1, {"say": "라면"}) == "라면 알림 지웠어요."
    assert rem.cancel_reply(1, {"all": False}) == "방금 맞춘 알림 지웠어요."
    assert rem.cancel_reply(3, {"all": True}) == "알림 3개 지웠어요."
    assert rem.cancel_reply(0, {}) == "지울 알림이 없어요."


def test_stop_playing_is_not_an_app_named_stop():
    for s in ("그만 틀어", "유튜브 그만 틀어", "그거 그만 틀어", "노래 이제 그만 들을래"):
        i = parse(s)
        assert i.kind == "media" and i.params == {"cmd": "play_pause"}, s
    for s in ("됐어 그만", "그만 됐어", "아니 됐어", "이제 그만", "그만 말해"):
        assert parse(s).kind == "hush", s
    assert parse("아이유 노래 틀어 줘").kind == "youtube"


def test_talk_style_pace_and_length_are_remembered():
    import brain
    import talk_style
    talk_style.save_json(talk_style.FILE, {})
    assert parse("천천히 말해 줘").kind == "talk_style"
    assert parse("대답이 너무 길어").params == {"length": "short"}
    assert parse("더 빠르게").kind == "more" and parse("빨리 말해 봐").kind != "talk_style"   # 영상 속도·'어서 말해'는 그대로
    d, said = talk_style.apply({"pace": "slower"})
    assert d["pace"] == -1 and said == "조금 더 천천히 말할게요." and talk_style.rate("+12%") == "+2%"
    talk_style.apply({"pace": "slower"})
    assert talk_style.apply({"pace": "slower"})[1] == "지금이 가장 천천히예요."
    assert talk_style.apply({"pace": "normal"})[0]["pace"] == 0 and talk_style.rate("+12%") == "+12%"
    talk_style.apply({"length": "short"})
    assert "한 문장" in brain._system("지훈", "")
    talk_style.apply({"length": "normal"})
    assert "한 문장, 길어도" not in brain._system("지훈", "")


def test_close_window_when_no_picture_is_open():
    """'창 닫아'는 띄운 사진이 없으면 앞 창을 닫는 말 (예전엔 아무것도 안 하고 '닫았어요')."""
    from assistant import Assistant
    from commands import Intent
    from config import load_settings
    s = load_settings()
    s["stt_engine"] = "vosk"
    a = Assistant(settings=s, start_audio=False)
    a.said = []
    a.speaker.say = lambda t: a.said.append(t)
    a.speaker.say_async = lambda t: a.said.append(t)
    a.ui.show = lambda *x, **k: None
    seen, orig = [], a.run_intent

    def spy(intent, text, follow_up):
        seen.append(intent.kind)
        if intent.kind == "window":
            return None
        return orig(intent, text, follow_up)
    a.run_intent = spy
    a.ui.images_showing = lambda: False
    a.ui.close_images = lambda: seen.append("closed_images")
    orig(Intent("image_close"), "창 닫아", False)
    assert seen == ["window"]
    seen.clear()
    a.ui.images_showing = lambda: True
    orig(Intent("image_close"), "창 닫아", False)
    assert seen == ["closed_images"] and a.said[-1] == "닫았어요."
    for t in ("창 내려", "새 탭", "노래 꺼봐", "지금 뭐 틀어져 있어", "광고 스킵"):
        assert parse(t).kind in ("window", "hotkey", "media", "now_playing", "click_text"), t
    assert parse("넘겨 줘").kind == "media"


def test_short_game_names_pick_right_app():
    """'놀'(롤을 잘못 적은 말)·'넷플'·'마듀'·'발로'가 엉뚱한 앱(메모장 등)과 비기지 않음."""
    import app_finder as af
    items = [af.Entry(n, "x", "start") for n in
             ["League of Legends", "Netflix", "Notepad", "Yu-Gi-Oh! Master Duel", "VALORANT", "Melon", "Steam"]]
    want = {"놀": "League of Legends", "넷플": "Netflix", "마듀": "Yu-Gi-Oh! Master Duel", "발로": "VALORANT",
            "메모장": "Notepad"}
    for spoken, name in want.items():
        (s1, top), (s2, _) = af.rank(spoken, items, top=2)
        assert top.name == name and s1 - s2 >= 0.1, (spoken, top.name, s1, s2)


def test_misheard_alias_not_sent_as_hint():
    import app_finder as af
    old = af._index
    try:
        af._index = [af.Entry("League of Legends", "x", "start")]
        v = af.vocab()
        assert "롤" in v and "놀" not in v
    finally:
        af._index = old
