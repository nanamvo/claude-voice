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
