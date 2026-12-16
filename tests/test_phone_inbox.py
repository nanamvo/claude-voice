"""휴대폰 비서 페이지 -> PC 명령함 (구글 문서) 시험."""
import json
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import phone_inbox as pi  # noqa: E402

NOW = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)


def ts(mins_ago=0):
    return (NOW - timedelta(minutes=mins_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_parse_lines_basic():
    text = f"제목\n#cmd a1b2c3 {ts(1)} | 유튜브 켜줘\n아무 글\n#cmd zz9 {ts(2)} | power:lock\n"
    got = pi.parse_lines(text)
    assert [(c, b) for c, _, b in got] == [("a1b2c3", "유튜브 켜줘"), ("zz9", "power:lock")]


@pytest.mark.parametrize("bad", ["#cmd x 2026 | 켜줘", "#cmd ab<1 2026-12-17T03:00:00Z | 켜", "cmd abc 2026-12-17T03:00:00Z | 켜",
                                 "#cmd abc 2026-12-17T03:00:00Z |   "])
def test_parse_lines_rejects(bad):
    assert pi.parse_lines(bad) == []


def test_parse_lines_ms_and_glued():
    t = "#cmd abc 2026-12-17T03:00:00.123Z | 볼륨 올려줘 #cmd def 2026-12-17T03:00:01Z | 다음 영상"
    got = pi.parse_lines(t)
    assert [b for _, _, b in got] == ["볼륨 올려줘", "다음 영상"]


def test_pick_new_age_and_dedupe():
    lines = pi.parse_lines(f"#cmd old1 {ts(30)} | 크롬 켜줘\n#cmd new1 {ts(2)} | 크롬 켜줘\n#cmd fut {ts(-20)} | 켜")
    st = {}
    assert pi.pick_new(lines, st, NOW) == [("new1", "크롬 켜줘")]
    assert set(st["done"]) == {"old1", "new1", "fut"}
    assert pi.pick_new(lines, st, NOW) == []


@pytest.mark.parametrize("body,what", [
    ("유튜브 켜줘", "run"), ("볼륨 올려줘", "run"), ("크롬 켜줘", "run"), ("노래 멈춰", "run"),
    ("PC에서 유튜브에서 님도하셈 부거 틀어줘", "run"), ("다음 영상", "run"), ("10초 앞으로", "run"),
    ("전체 화면", "run"), ("10분 뒤에 빨래 알려줘", "run"), ("메모해 우유 사기", "run"),
    ("컴퓨터에서 네이버 열어줘", "run"), ("유튜브 켜고 볼륨 올려줘", "run"),
    ("power:lock", "power"), ("power:shutdown", "power"), ("컴퓨터 꺼줘", "power"), ("화면 잠가줘", "power"),
    ("power:format", "skip"), ("날씨 어때", "skip"), ("엔터 눌러", "skip"), ("안녕", "skip"),
])
def test_decide(body, what):
    assert pi.decide(body)[0] == what


def test_decide_power_value():
    assert pi.decide("컴퓨터 꺼줘") == ("power", "shutdown")
    assert pi.decide("power:cancel") == ("power", "cancel")


def test_decide_strips_where():
    what, text = pi.decide("PC에서 크롬 켜줘")
    assert what == "run" and not text.lower().startswith("pc")


def test_parse_reply():
    inner = json.dumps({"id": "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789abcdef", "lines": ["#cmd a 2026-12-17T03:00:00Z | 켜"], "error": ""})
    out = json.dumps({"type": "result", "is_error": False, "result": "```json\n" + inner + "\n```"})
    doc, lines, err = pi.parse_reply(out, "")
    assert doc.startswith("1AbC") and lines == ["#cmd a 2026-12-17T03:00:00Z | 켜"] and err == ""
    doc2, _, _ = pi.parse_reply(out, "keepme")
    assert doc2 == "keepme"
    bad = json.dumps({"id": "../etc", "lines": []})
    assert pi.parse_reply(json.dumps({"result": bad}), "")[0] == ""
    assert pi.parse_reply(json.dumps({"result": "x", "is_error": True}), "d")[2]


def test_interval():
    away = dict(idle=None, hour=14)
    assert pi.interval({}, {"last_cmd": 1000.0}, 1000.0 + 60, **away) == 90          # 막 부탁 받음
    assert pi.interval({}, {"last_cmd": 1000.0}, 1000.0 + 3600, **away) == 180       # 자리 비움 기본
    assert pi.interval({}, {}, 10 ** 9, **away) == 360                               # 오래 부탁 없음
    assert pi.interval({}, {}, 10 ** 9, idle=30.0, hour=14) == 900                   # PC 앞에 있음
    assert pi.interval({}, {}, 10 ** 9, idle=None, hour=3) == 1200                   # 새벽
    assert pi.interval({}, {"last_cmd": 10 ** 9 - 60}, 10 ** 9, idle=30.0, hour=3) == 90   # 방금 부탁이면 언제든 빨리
    assert pi.interval({"phone_inbox_min": 5}, {"last_cmd": 10.0}, 20.0 + 3600, **away) == 300
    assert pi.idle_seconds() is None or pi.idle_seconds() >= 0


def test_run_once(tmp_path, monkeypatch):
    monkeypatch.setattr(pi, "_path", lambda: tmp_path / "phone_inbox.json")
    now = datetime.now(timezone.utc)
    t = lambda m: (now - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    lines = [f"#cmd xc1 {t(1)} | 크롬 켜줘", f"#cmd xc2 {t(1)} | power:lock", f"#cmd xc3 {t(1)} | 카톡 보내줘 엄마한테 안녕",
             f"#cmd xc4 {t(40)} | 크롬 켜줘"]
    monkeypatch.setattr(pi, "read_doc", lambda s, d: ("DOCID_abcdefghijklmnopqrstu", lines, ""))
    import server_link
    ran, pw = [], []
    monkeypatch.setattr(server_link, "run_remote", lambda bot, text, lock: ran.append(text) or [])
    monkeypatch.setattr(server_link, "do_power", lambda bot, a, lock=None: pw.append(a) or (True, ""))
    assert pi.run_once(object(), {}, threading.Lock()) == 2
    assert ran == ["크롬 켜줘"] and pw == ["lock"]
    st = pi.load_state()
    assert st["doc_id"] == "DOCID_abcdefghijklmnopqrstu" and {"xc1", "xc2", "xc3", "xc4"} <= set(st["done"])
    assert pi.run_once(object(), {}, threading.Lock()) == 0 and ran == ["크롬 켜줘"]


def test_run_once_read_error(tmp_path, monkeypatch):
    monkeypatch.setattr(pi, "_path", lambda: tmp_path / "phone_inbox.json")
    monkeypatch.setattr(pi, "read_doc", lambda s, d: ("", [], "못 읽음"))
    assert pi.run_once(object(), {}, threading.Lock()) == 0
    assert pi.load_state()["last_error"] == "못 읽음"


def test_start_off():
    assert pi.start(object(), {"phone_inbox": False}) is False


def test_prompt_read_only():
    p = pi._prompt("")
    assert pi.DOC_NAME in p and "고치거나" in p
    assert "ABC" in pi._prompt("ABC")
