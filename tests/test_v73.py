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


def test_reminder_weekdays_and_wake_morning():
    from korean_time import parse_reminder, say_time
    now = datetime(2026, 12, 16, 18, 37)   # 수요일 저녁
    r = parse_reminder("다음 주 월요일 아침 9시에 알려 줘", now)
    assert r.due == datetime(2026, 12, 21, 9, 0)
    assert "월요일" in say_time(r.due, now)
    r = parse_reminder("금요일 저녁 6시에 회식 알려 줘", now)
    assert r.due == datetime(2026, 12, 18, 18, 0) and r.label == "회식"
    assert parse_reminder("수요일 3시 알려 줘", now).due == datetime(2026, 12, 23, 15, 0)   # 오늘 3시는 지났으니 다음 주
    assert parse_reminder("다다음 주 화요일 10시", now).due == datetime(2026, 12, 29, 10, 0)
    assert parse_reminder("열 시 반에 깨워 줘", now).due == datetime(2026, 12, 17, 10, 30)  # 밤 10시 반이 아니라 아침
    assert parse_reminder("5시에 전화하라고 알려 줘", now).label == "전화"


def test_repeating_reminders_parse_and_roll_forward():
    from korean_time import next_due, parse_reminder, say_repeat
    now = datetime(2026, 12, 18, 18, 37)   # 금요일 저녁
    r = parse_reminder("평일 아침 7시 알람", now)
    assert r.repeat == "weekdays" and r.due == datetime(2026, 12, 21, 7, 0)   # 주말 건너뛰고 월요일
    r = parse_reminder("매주 월요일 9시에 회의 알려 줘", now)
    assert r.repeat == "weekly" and r.label == "회의" and say_repeat(r.due, r.repeat) == "매주 월요일 오전 9시"
    assert parse_reminder("매일 아침 7시에 깨워 줘", now).repeat == "daily"
    assert parse_reminder("주말 9시에 깨워 줘", now).due == datetime(2026, 12, 19, 9, 0)
    # 울린 뒤 다음 번: 금요일 아침 평일 알람 -> 월요일, 며칠 꺼져 있었어도 지금 이후로
    assert next_due(datetime(2026, 12, 18, 7, 0), "weekdays", datetime(2026, 12, 18, 7, 0, 5)) == datetime(2026, 12, 21, 7, 0)
    assert next_due(datetime(2026, 12, 14, 7, 0), "daily", datetime(2026, 12, 18, 10, 0)) == datetime(2026, 12, 19, 7, 0)


def test_repeating_reminder_rings_and_stays(tmp_path, monkeypatch):
    import time as _t
    fired = []
    r = rem.Reminders(lambda it, late=False: fired.append(it["label"]))
    r.items = []
    r._save = lambda: None
    past = datetime.now() - timedelta(seconds=2)
    r.add(past, "약속", "reminder", "daily")
    r.add(past, "한 번", "reminder")
    r.start()
    _t.sleep(1.5)
    r.stop()
    assert sorted(fired) == ["약속", "한 번"]
    assert [i["label"] for i in r.items] == ["약속"]
    assert datetime.fromisoformat(r.items[0]["due"]) > datetime.now()


def _fresh():
    r = rem.Reminders(lambda it, late=False: None)
    r.items = []
    r._save = lambda: None
    return r


def test_extend_moves_running_timer_first():
    r = _fresh()
    now = datetime(2026, 12, 16, 20, 0, 0)
    r.add(now + timedelta(minutes=30), "회의", "reminder")
    r.add(now + timedelta(minutes=3), "라면", "timer")
    how, it = r.extend(5, now=now)
    assert how == "extend" and it["label"] == "라면"
    assert datetime.fromisoformat(it["due"]) == now + timedelta(minutes=8)
    msg = rem.extend_reply(how, it, 5, now=now)
    assert msg.startswith("라면 타이머 5분 늘렸어요.") and "8분" in msg


def test_extend_after_ring_snoozes_and_none_when_nothing():
    r = _fresh()
    now = datetime(2026, 12, 16, 7, 0, 0)
    assert r.extend(5, now=now) == ("none", None)
    assert rem.extend_reply("none", None, 5) == "늘릴 알림이 없어요."
    r.last_fired = ({"label": "기상", "kind": "reminder"}, now - timedelta(minutes=1))
    how, it = r.extend(5, now=now)
    assert how == "snooze" and it["label"] == "기상"
    assert datetime.fromisoformat(it["due"]) == now + timedelta(minutes=5)
    # 오래전에 울린 건 미루지 않음
    r2 = _fresh()
    r2.last_fired = ({"label": "기상", "kind": "reminder"}, now - timedelta(hours=1))
    assert r2.extend(5, now=now)[0] == "none"


def test_remaining_time_reply():
    now = datetime(2026, 12, 16, 20, 0, 0)
    items = [{"due": (now + timedelta(minutes=40)).isoformat(), "label": "회의", "kind": "reminder"},
             {"due": (now + timedelta(minutes=3)).isoformat(), "label": "타이머", "kind": "timer"}]
    msg = rem.list_reply(items, now=now, left=True)
    assert msg.startswith("타이머 3분") and msg.endswith("남았어요.")
    assert rem.list_reply([], left=True) == "맞춰 둔 타이머가 없어요."
    assert rem.list_reply(items, now=now).startswith("알림 2개 있어요.")


def test_extend_and_left_commands():
    assert parse("5분 더").kind == "reminder_extend"
    assert parse("5분 더").params["minutes"] == 5
    assert parse("타이머 3분 연장해 줘").params["minutes"] == 3
    assert parse("5분만 더 잘게").kind == "reminder_extend"
    assert parse("조금만 더 잘래").params["minutes"] == 5
    assert parse("타이머 얼마나 남았어").kind == "reminder_list"
    assert parse("타이머 얼마나 남았어").params["left"] is True
    assert parse("알림 뭐 있어").params.get("left") is False


def test_mute_is_explicit_on_or_off():
    assert parse("음소거 해 줘").params["dir"] == "mute_on"
    assert parse("소리 꺼").params["dir"] == "mute_on"
    for s in ("음소거 풀어 줘", "음소거 해제", "소리 다시 켜", "소리 켜 줘", "뮤트 풀어"):
        assert parse(s).params["dir"] == "mute_off", s


def test_mute_keys_set_state_without_knowing_it(monkeypatch):
    import actions
    pressed = []
    monkeypatch.setattr(actions, "press", lambda k, n=1: pressed.append(k))
    actions.volume("mute_on")
    assert pressed == ["volume_up", "volume_down", "volume_mute"]
    pressed.clear()
    actions.volume("mute_off")
    assert pressed == ["volume_up", "volume_down"]


def test_move_alarm_keeps_morning_and_picks_one():
    r = _fresh()
    now = datetime(2026, 12, 16, 22, 0, 0)
    r.add(datetime(2026, 12, 17, 6, 0), "기상", "reminder")
    p = parse("알람 일곱 시로 바꿔 줘").params
    it = r.move(p, p["due"], now=now)
    assert it and datetime.fromisoformat(it["due"]) == datetime(2026, 12, 17, 7, 0)
    assert rem.move_reply(it, p, now=now).startswith("기상 알림을 내일")
    # 두 개 중 어느 건지 모르면 손대지 않음
    r.add(datetime(2026, 12, 17, 9, 0), "회의", "reminder")
    p2 = parse("내일 아침 알람 여덟 시로").params
    assert r.move(p2, p2["due"], now=now) is None
    p3 = parse("여섯 시 알람 일곱 시 반으로 옮겨 줘").params
    assert r.move(p3, p3["due"], now=now) is None   # 이미 7시로 옮겨서 6시 알람 없음
    p4 = parse("아홉 시 알람 열 시로 바꿔 줘").params
    it4 = r.move(p4, p4["due"], now=now)
    assert datetime.fromisoformat(it4["due"]) == datetime(2026, 12, 17, 10, 0)


def test_timer_again_and_stop():
    r = _fresh()
    import time as _t
    now = datetime.now()
    r.add(now + timedelta(minutes=3), "라면", "timer")
    r.add(now + timedelta(hours=1), "회의", "reminder")
    it = r.again(now=now + timedelta(minutes=1))
    assert it["label"] == "라면" and len([i for i in r.items if i["kind"] == "timer"]) == 1
    left = datetime.fromisoformat(it["due"]) - (now + timedelta(minutes=1))
    assert abs(left.total_seconds() - 180) < 3
    assert rem.again_reply(it, now=now + timedelta(minutes=1)).endswith("타이머 다시 시작했어요.")
    # '타이머 멈춰'는 회의 알림이 아니라 타이머를 지움
    p = parse("타이머 멈춰").params
    assert r.cancel(p.get("all", False), kind=p.get("kind", "")) == 1
    assert [i["label"] for i in r.items] == ["회의"]
    assert r.cancel(kind="timer") == 0
    assert r.again() is None


def test_restart_words_dont_reboot_pc():
    assert parse("타이머 다시 시작").kind == "reminder_again"
    assert parse("게임 다시 시작").kind != "power"
    assert parse("노래 처음부터 다시 시작").kind != "power"
    assert parse("컴퓨터 재시작해 줘").kind == "power"
    assert parse("알람 일곱 시로 바꿔 줘").kind == "reminder_move"
    assert parse("카톡으로 바꿔 줘").kind == "switch_window"
    assert parse("일곱 시로 알람 맞춰 줘").params["label"] == "알림"
    assert parse("내일 알람 뭐야").kind == "reminder_list"


def test_vague_event_reminders_ask_back():
    for s in ("점심 먹고 알려 줘", "퇴근할 때 알려 줘", "자기 전에 약 먹으라고 알려 줘", "회의 끝나면 알려 줘"):
        assert parse(s).kind == "reminder_ask", s
    for s in ("퇴근 시간 알려 줘", "출근길 날씨 알려 줘", "오늘 뭐 먹고 사는지 알려 줘"):
        assert parse(s).kind != "reminder_ask", s
    assert rem.ask_reply("점심 먹고 알려 줘").startswith("그게 몇 시쯤일지")
    assert rem.ask_reply("이따 알려 줘") == "몇 시에, 또는 몇 분 뒤에 알려 드릴까요?"
    p = parse("일 분만 기다렸다 알려 줘")
    assert p.kind == "reminder" and abs((p.params["due"] - datetime.now()).total_seconds() - 60) < 5


def test_backchannel_never_stops_but_stop_words_do():
    sys.argv = ["x"]
    from assistant import Assistant
    for w in ("응", "어", "그래", "음", "네", "아하", "알았어", "오케이", "맞아"):
        assert not Assistant._is_stop(w), w
    for w in ("잠깐", "잠깐만요", "잠시만", "그만", "멈춰", "스톱", "조용히 해", "그만해"):
        assert Assistant._is_stop(w), w
