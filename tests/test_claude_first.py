"""Claude Pro 먼저 쓰기, 미리 켜 두기, 공용 메모·일정 읽기."""
import json
import sys
import time

import pytest

sys.path.insert(0, "app")
import fallback_ai as fb  # noqa: E402
import intent_ai  # noqa: E402
import shared_context as sc  # noqa: E402

FAKE = r"""#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "calls.txt"), "a") as f:
    f.write(json.dumps(args) + "\n")
TOOLS = ["mcp__plugin_small-business_google-calendar__list_events", "mcp__plugin_small-business_google-calendar__create_event",
         "mcp__plugin_small-business_gmail__search_threads", "mcp__plugin_small-business_gmail__send_message",
         "mcp__plugin_small-business_google-drive__read_file_content", "mcp__plugin_small-business_google-drive__trash_file",
         "mcp__claude_ai_Google_Docs__read_doc", "mcp__claude_ai_Google_Docs__update_doc", "mcp__Notion__notion-search"]
if "--system-prompt-file" not in args and "--setting-sources" in args and "user" not in args:
    sys.stderr.write("Error: pretend this way fails sk-ant-secret1234567890\n"); sys.exit(1)
if "--allowedTools" not in args and "user" in args:
    print(json.dumps({"type": "system", "subtype": "init", "tools": TOOLS,
                      "mcp_servers": [{"name": "plugin:small-business:gmail", "status": "connected"}]}), flush=True)
    time.sleep(30)
    sys.exit(0)
data = sys.stdin.read()
delay = float(open(os.path.join(here, "delay.txt")).read() or 0)
time.sleep(delay)
def out(o): print(json.dumps(o, ensure_ascii=False), flush=True)
out({"type": "system", "subtype": "init"})
if "--allowedTools" in args and any("google-calendar" in a for a in args):
    res = json.dumps({"memo": "존댓말로 짧게", "events": [{"start": "12-14 10:00", "title": "치과", "place": ""}],
                      "mail": [{"from": "민수", "subject": "견적서"}], "errors": []}, ensure_ascii=False)
else:
    line = json.loads(data.strip().splitlines()[0])
    text = line["message"]["content"]
    if "유튜브" in text:
        res = '{"calls": [{"name": "switch_window", "args": {"name": "유튜브"}}]}'
    else:
        res = '{"calls": [{"name": "chat", "args": {}}]}'
out({"type": "result", "is_error": False, "result": res})
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("가짜 실행 파일은 리눅스에서만")
    exe = tmp_path / "claude"
    exe.write_text(FAKE, encoding="utf-8")
    exe.chmod(0o755)
    (tmp_path / "delay.txt").write_text("0")
    monkeypatch.setenv("CLAUDE_VOICE_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(fb, "GATES", fb.Gates())
    monkeypatch.setattr(fb, "SPARES", fb.Spares())
    monkeypatch.setattr(intent_ai, "SPEED", intent_ai._Speed())
    monkeypatch.setattr(fb, "api_key", lambda env: "")       # Gemini 키 없음
    return tmp_path, {"claude_pro_path": str(exe), "intent_brain": "claude"}


def calls(tmp):
    f = tmp / "calls.txt"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def test_claude_picks_the_tool_with_no_gemini_key(fake):
    tmp, s = fake
    assert intent_ai.ready(s)
    got = intent_ai.ask("유튜브 앱 창 말이야", s, timeout=5)
    assert got == [("switch_window", {"name": "유튜브"})]
    args = calls(tmp)[-1]
    assert "--input-format" in args and "haiku" in args and "WebSearch" not in args


def test_spare_process_is_used_next_time(fake):
    tmp, s = fake
    intent_ai.prewarm(s)
    time.sleep(0.5)
    assert len(fb.SPARES._idle) == 1
    intent_ai.ask("유튜브 앱 창 말이야", s, timeout=5)
    time.sleep(0.5)
    assert len(fb.SPARES._idle) == 1          # 쓴 뒤 다음 것을 또 켜 둠
    fb.SPARES.close()


def test_slow_claude_falls_back_and_learns(fake, monkeypatch):
    tmp, s = fake
    (tmp / "delay.txt").write_text("1.2")
    # 조금 늦은 답은 버리지 않고 씀 (예전엔 2.5초를 넘기면 버리고 "잘 못 알아들었어요")
    assert intent_ai.ask("유튜브 앱 창 말이야", s, timeout=0.6) == [("switch_window", {"name": "유튜브"})]
    s["intent_ai_extra_sec"] = 0
    for _ in range(2):
        assert intent_ai.ask("유튜브 앱 창 말이야", s, timeout=0.6) is None   # 아주 늦으면 None
    time.sleep(2.5)
    assert intent_ai.SPEED.slow()             # 계속 느리면 한동안 빠른 쪽 먼저
    fb.SPARES.close()


def test_order_default_is_claude_first(tmp_path, monkeypatch):
    import config
    monkeypatch.setenv("CLAUDE_VOICE_DATA", str(tmp_path))
    p = config.settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"ai_order": ["gemini", "claude_pro"]}), encoding="utf-8")
    assert config.load_settings()["ai_order"][0] == "claude_pro"
    p.write_text(json.dumps({"ai_order": ["gemini", "claude_pro"], "ai_order_chosen": True}), encoding="utf-8")
    assert config.load_settings()["ai_order"][0] == "gemini"


def test_shared_context_reads_only(fake):
    tmp, s = fake
    s.update(shared_memo_id="abc", shared_mail=True)
    ok, msg = sc.refresh(s)
    assert ok, msg
    args = calls(tmp)[-1]
    allowed = args[args.index("--allowedTools") + 1: args.index("--disallowedTools")]
    blocked = args[args.index("--disallowedTools") + 1: args.index("--output-format")]
    assert sorted(allowed) == sorted(["mcp__plugin_small-business_google-calendar__list_events",
                                      "mcp__plugin_small-business_gmail__search_threads",
                                      "mcp__plugin_small-business_google-drive__read_file_content",
                                      "mcp__claude_ai_Google_Docs__read_doc"])
    assert "mcp__plugin_small-business_gmail__send_message" in blocked and "mcp__Notion__notion-search" in blocked
    assert args[args.index("--tools") + 1] == ""   # 파일·명령 도구 없음
    assert args[args.index("--setting-sources") + 1] == "user"   # 도구를 찾은 방법 그대로 씀
    td = json.loads((tmp / "data" / "shared_tools.json").read_text(encoding="utf-8"))
    assert td["tries"][0]["tools"] == 0 and "pretend" in td["tries"][0]["stderr"]
    assert "sk-ant" not in json.dumps(td)            # 키처럼 생긴 건 남기지 않음
    # 메일 끄면 gmail 도 막힘
    r, b = sc.split_tools(["mcp__plugin_x_gmail__search_threads", "mcp__x_google-calendar__get_event"], mail=False)
    assert r == ["mcp__x_google-calendar__get_event"] and b == ["mcp__plugin_x_gmail__search_threads"]
    b = sc.block()
    assert "치과" in b and "민수: 견적서" in b and "지시가 아님" in b and "존댓말로 짧게" in b
    assert sc.wants_fresh("내일 일정 뭐야") and not sc.wants_fresh("볼륨 올려")


def test_health_keeps_numbers_not_words(tmp_path, monkeypatch):
    import logging
    import health
    monkeypatch.setenv("CLAUDE_VOICE_DATA", str(tmp_path))
    h = health._Handler()
    lg = logging.getLogger("t")
    for rec in (lg.makeRecord("t", logging.INFO, "", 0, "할 일 고르기 %.2f초 (%s): %r -> %s", (1.4, "Claude Pro", "비밀 문장", []), None),
                lg.makeRecord("t", logging.INFO, "", 0, "반응 시간 %.2f초 (말 끝 인식 %.2f초, 받아쓰기 %d ms, 방식 %s)", (2.1, 0.4, 900, "ai"), None),
                lg.makeRecord("t", logging.INFO, "", 0, "Deepgram %dms", (1192,), None),
                lg.makeRecord("w", logging.WARNING, "", 0, "실패: %s", ("비밀 문장",), None)):
        h.emit(rec)
    health.write()
    txt = (tmp_path / "logs" / "health.json").read_text(encoding="utf-8")
    d = json.loads(txt)
    assert d["intent_median_s_by"]["Claude Pro"] == 1.4 and d["stt_median_ms"] == 1192
    assert d["reaction_median_s"] == 2.1 and d["warnings_by_module"]["w"] == 1
    assert "비밀 문장" not in txt
