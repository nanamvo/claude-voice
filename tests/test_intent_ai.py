"""규칙이 못 알아들은 명령을 AI 도구 호출로 고르는 층 + 창 다루기 (AI 는 가짜로)."""
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import actions  # noqa: E402
import fallback_ai as fb  # noqa: E402
import intent_ai  # noqa: E402
import winctl  # noqa: E402
from tests_helpers_flow import make, seg  # noqa: E402


def test_worth_trying_only_command_like():
    assert intent_ai.worth_trying("메모장 켜고 장보기 목록 적어줘")
    assert intent_ai.worth_trying("아까 그거 다시")
    assert intent_ai.worth_trying("저 노래 좀 크게 틀어봐")
    assert not intent_ai.worth_trying("파이썬이 뭐야")
    assert not intent_ai.worth_trying("양자역학 쉽게 설명해줘")
    assert not intent_ai.worth_trying("")


def test_to_intents_maps_and_checks_values():
    got = intent_ai.to_intents([("open_app", {"name": "메모장"}), ("type_text", {"text": "우유"}),
                                ("volume", {"dir": "set", "amount": 300}), ("window", {"op": "explode"})], "x")
    assert got == [("open_app", {"name": "메모장"}), ("type_text", {"text": "우유"}),
                   ("volume", {"dir": "set", "amount": 100})]
    assert intent_ai.to_intents([("chat", {})], "x") is None
    assert intent_ai.to_intents([("clarify", {"question": "누구한테요?"})], "x") == [("clarify", {"question": "누구한테요?"})]
    r = intent_ai.to_intents([("reminder", {"after_minutes": 10, "label": "라면"})], "x")
    assert r == [("rephrase", {"text": "10분 뒤에 라면 알려줘"})]
    assert intent_ai.to_intents([("open_settings", {"page": "블루투스"})], "x")[0][1]["uri"] == "ms-settings:bluetooth"


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_call_reads_tool_calls_and_retries_without_effort(monkeypatch):
    bodies = []

    def post(p, body, timeout, key=None):
        bodies.append(dict(body))
        if "reasoning_effort" in body:
            raise fb.FallbackError("Gemini 400 bad field")
        msg = {"tool_calls": [{"function": {"name": "close_app", "arguments": json.dumps({"name": "유튜브"})}},
                              {"function": {"name": "rm_rf", "arguments": "{}"}}]}
        return _Resp(json.dumps({"choices": [{"message": msg}]}).encode())

    monkeypatch.setattr(fb, "_post", post)
    monkeypatch.setattr(fb, "order", lambda s: [fb.PROVIDERS["gemini"]])
    intent_ai._NO_EFFORT.clear()
    calls = intent_ai.ask("유튜브 좀 꺼봐", {}, timeout=2)
    assert calls == [("close_app", {"name": "유튜브"})]   # 모르는 도구는 버림
    assert "reasoning_effort" in bodies[0] and "reasoning_effort" not in bodies[1]
    assert bodies[1]["tools"] and bodies[1]["tool_choice"] == "auto"


def test_slow_ai_falls_back_to_chat(monkeypatch):
    def post(p, body, timeout, key=None):
        time.sleep(1.0)
        raise fb.FallbackError("늦음")
    monkeypatch.setattr(fb, "_post", post)
    monkeypatch.setattr(fb, "order", lambda s: [fb.PROVIDERS["gemini"]])
    t0 = time.time()
    assert intent_ai.ask("뭐 좀 켜줘", {"intent_ai_extra_sec": 0}, timeout=0.5) is None
    assert time.time() - t0 < 0.9


def test_compound_command_runs_in_order(monkeypatch):
    a = make()
    monkeypatch.setattr(intent_ai, "ask", lambda *a_, **k: [("open_app", {"name": "메모장"}),
                                                             ("type_text", {"text": "우유, 계란"})])
    monkeypatch.setattr(time, "sleep", lambda s: None)
    a.handle_segment(seg("클로드 메모장 켜고 장보기 목록 적어줘"))
    assert ("type_text", "우유, 계란") in actions.performed
    assert not a.brain.calls       # 대화로 새지 않음


def test_clarify_then_answer(monkeypatch):
    a = make()
    seen = []

    def ask(text, *a_, **k):
        seen.append(text)
        if len(seen) == 1:
            return [("clarify", {"question": "어떤 노래요?"})]
        return [("youtube", {"query": "아이유 밤편지", "play": True})]
    monkeypatch.setattr(intent_ai, "ask", ask)
    a.handle_segment(seg("클로드 그 노래 틀어줘"))
    assert a.said[-1] == "어떤 노래요?" and a.pending["type"] == "clarify"
    a.handle_segment(seg("아이유 밤편지"))
    assert "아이유 밤편지" in seen[1] and "그 노래 틀어줘" in seen[1]
    assert any(x[0] == "open_url" and "youtube" in x[1] for x in actions.performed)


def test_ai_chat_choice_goes_to_chat(monkeypatch):
    a = make()
    monkeypatch.setattr(intent_ai, "ask", lambda *a_, **k: [("chat", {})])
    a.handle_segment(seg("클로드 오늘 좀 피곤한데 뭐 할까 정해줘"))
    assert a.brain.calls


def test_close_youtube_tab_not_whole_browser():
    winctl.FAKE_WINDOWS = [winctl.Win(1, "고양이 - YouTube - Chrome", "chrome.exe"),
                           winctl.Win(2, "메모장", "notepad.exe")]
    try:
        a = make()
        a.handle_segment(seg("클로드 유튜브 좀 꺼줘"))
        assert ("win_close_tab", "고양이 - YouTube - Chrome") in actions.performed
        assert not any(x[0] == "open_url" for x in actions.performed)
        a.handle_segment(seg("메모장 닫아줘"))
        assert ("win_close", "메모장") in actions.performed
        a.handle_segment(seg("디스코드 닫아"))
        assert "못 찾았어요" in a.said[-1]
    finally:
        winctl.FAKE_WINDOWS = None


def test_switch_window_and_desktop():
    winctl.FAKE_WINDOWS = [winctl.Win(1, "크롬", "chrome.exe"), winctl.Win(5, "카카오톡", "kakaotalk.exe")]
    try:
        a = make()
        a.handle_segment(seg("클로드 카톡 창으로 바꿔줘"))
        assert ("win_focus", "카카오톡") in actions.performed
        a.handle_segment(seg("바탕화면 보여줘"))
        assert ("hotkey", ("win", "d")) in actions.performed
    finally:
        winctl.FAKE_WINDOWS = None


def test_recycle_bin_needs_yes():
    a = make()
    a.handle_segment(seg("클로드 휴지통 비워줘"))
    assert ("empty_recycle_bin",) not in actions.performed and "되돌릴 수 없어요" in a.said[-1]
    a.handle_segment(seg("응"))
    assert ("empty_recycle_bin",) in actions.performed


def test_type_and_clipboard(monkeypatch):
    monkeypatch.setenv("CLAUDE_VOICE_FAKE_CLIP", "복사한 문장")
    a = make()
    a.handle_segment(seg("클로드 안녕하세요 라고 써줘"))
    assert ("type_text", "안녕하세요") in actions.performed
    a.handle_segment(seg("복사한 거 읽어줘"))
    assert a.said[-1] == "복사한 문장"


def test_weather_coin_fx_facts(monkeypatch):
    import web_lookup as w

    def fake(url, timeout=3.0):
        if "geocoding" in url:
            assert "%EB%B6%80%EC%82%B0" in url   # 부산
            return {"results": [{"name": "부산", "latitude": 35.1, "longitude": 129.0}]}
        if "forecast" in url:
            return {"current": {"temperature_2m": 7.4, "apparent_temperature": 4.1, "weather_code": 3,
                                "wind_speed_10m": 12},
                    "daily": {"weather_code": [3, 61], "temperature_2m_min": [2, 3], "temperature_2m_max": [9, 8],
                              "precipitation_probability_max": [10, 80]}}
        if "upbit" in url:
            return [{"trade_price": 150000000.0, "signed_change_rate": -0.012}]
        if "er-api" in url:
            return {"rates": {"KRW": 9.1}, "time_last_update_utc": "Sun, 13 Dec 2026 00:00:01 +0000"}
        raise AssertionError(url)
    monkeypatch.setattr(w, "_json", fake)
    t = w.facts("오늘 부산 날씨 어때")
    assert "부산" in t and "흐림" in t and "내일: 약한 비" in t and "80%" in t
    assert "150,000,000원" in w.facts("비트코인 지금 얼마야")
    assert "100 JPY = 910.0원" in w.facts("엔화 환율 얼마야")
    assert w.facts("파이썬이 뭐야") == ""


def test_search_tag_is_not_spoken_and_becomes_query():
    import brain
    st = {"action": "none"}
    out = list(brain._tagged_sentences(iter(["@sea", "rch 손흥민 ", "어제 경기 결과"]), st))
    assert out == [] and st["action"] == "search" and st["search"] == "손흥민 어제 경기 결과"
    st = {"action": "none"}
    assert list(brain._tagged_sentences(iter(["@none 안녕하세요. 반가워요."]), st)) == ["안녕하세요.", "반가워요."]


def test_chat_search_tag_runs_web_answer(monkeypatch):
    a = make()
    got = []

    def stream(text, follow_up, state, context=""):
        state["action"] = "search"
        state["search"] = "손흥민 어제 경기"
        return iter([])
    a.brain.chat_stream = stream
    monkeypatch.setattr(a, "_web_answer", lambda q, t, f: got.append(q))
    a.speaker.say_stream = lambda gen, **k: "".join(gen)
    a._chat("손흥민 어제 어땠어", False)
    assert got == ["손흥민 어제 경기"]


def test_undo_reopens_closed_tab_and_volume():
    winctl.FAKE_WINDOWS = [winctl.Win(1, "고양이 - YouTube - Chrome", "chrome.exe")]
    try:
        a = make()
        a.handle_segment(seg("클로드 되돌려 줘"))
        assert "되돌릴 수 있는 게 없어요" in a.said[-1]
        a.handle_segment(seg("클로드 유튜브 꺼줘"))
        actions.performed.clear()
        a.handle_segment(seg("방금 거 다시 열어 줘"))
        assert ("hotkey", ("ctrl", "shift", "t")) in actions.performed
        a.handle_segment(seg("소리 줄여"))
        actions.performed.clear()
        a.handle_segment(seg("방금 거 취소"))
        assert ("hotkey", ("volume_up",)) in actions.performed
    finally:
        winctl.FAKE_WINDOWS = None


def test_close_this_uses_front_window():
    winctl.FAKE_WINDOWS = [winctl.Win(1, "고양이 - YouTube - Chrome", "chrome.exe"), winctl.Win(2, "메모장", "notepad.exe")]
    try:
        a = make()
        a.handle_segment(seg("클로드 이거 꺼줘"))
        assert ("win_close_tab", "고양이 - YouTube - Chrome") in actions.performed
        assert "탭을 닫았어요" in a.said[-1]
        a.handle_segment(seg("다시 켜줘"))
        assert ("hotkey", ("ctrl", "shift", "t")) in actions.performed
    finally:
        winctl.FAKE_WINDOWS = None


def test_ai_gets_front_window(monkeypatch):
    seen = {}

    def fake_call(p, text, recent, apps, timeout, active="", *rest):
        seen["active"] = active
        return {"choices": [{"message": {"tool_calls": [{"function": {"name": "undo", "arguments": "{}"}}]}}]}
    monkeypatch.setattr(intent_ai, "_call", fake_call)
    monkeypatch.setattr(fb, "order", lambda s: [fb.PROVIDERS["gemini"]])
    calls = intent_ai.ask("저거 원상복구 좀", {}, [], [], timeout=1, active="메모장 (notepad.exe)")
    assert seen["active"] == "메모장 (notepad.exe)"
    assert intent_ai.to_intents(calls, "x") == [("undo", {})]


def test_find_file_opens_newest_and_never_runs_programs(tmp_path):
    import os
    d = tmp_path / "Documents" / "회사"
    d.mkdir(parents=True)
    old = d / "견적서_1월.xlsx"
    new = d / "견적서_3월.xlsx"
    old.write_text("x")
    new.write_text("x")
    os.utime(old, (1, 1))
    (tmp_path / "Downloads").mkdir()
    (tmp_path / "Downloads" / "견적서_설치.exe").write_text("x")
    (tmp_path / "AppData").mkdir()
    (tmp_path / "AppData" / "견적서_숨김.xlsx").write_text("x")
    winctl.FILE_ROOTS = [tmp_path]
    try:
        a = make()
        a.handle_segment(seg("클로드 견적서 엑셀 파일 열어줘"))
        assert ("open_path", str(new)) in actions.performed
        assert "1개 더" in a.said[-1]
        actions.performed.clear()
        a.handle_segment(seg("클로드 견적서 파일 찾아줘"))
        assert any(x[0] == "reveal" for x in actions.performed)
        assert not any(x[0] == "open_path" and x[1].endswith(".exe") for x in actions.performed)
        a.handle_segment(seg("클로드 계약서 파일 열어줘"))
        assert "못 찾았어요" in a.said[-1]
        found = winctl.find_files(["견적서"])
        assert all("AppData" not in str(f) for f in found)
    finally:
        winctl.FILE_ROOTS = None


def test_find_file_tool_mapping():
    out = intent_ai.to_intents([("find_file", {"words": ["자기소개서"], "open": True})], "x")
    assert out == [("find_file", {"words": ["자기소개서"], "kind": "", "when": "", "act": "open"})]


def test_change_of_mind_is_not_learned_as_mishearing(monkeypatch):
    import voice_learn
    learned = []
    monkeypatch.setattr(voice_learn, "remember_pair", lambda pair: learned.append(pair) or True)
    a = make()
    a.handle_segment(seg("클로드 크롬 켜줘"))
    a.handle_segment(seg("아니 크롬 말고 엣지"))
    assert a.said and "엣지" in " ".join(a.said[-2:])
    assert not learned
    a.handle_segment(seg("아니 그거 말고"))
    assert a.said[-1] == "어떤 걸로 할까요?"


def test_quick_phrases():
    winctl.FAKE_WINDOWS = [winctl.Win(1, "(2) 아이유 - 밤편지 - YouTube - Chrome", "chrome.exe")]
    try:
        a = make()
        a.handle_segment(seg("클로드 지금 나오는 노래 뭐야"))
        assert a.said[-1] == "지금 아이유 - 밤편지 나오고 있어요."
        a.handle_segment(seg("뭐라고"))
        assert a.said[-1] == "지금 아이유 - 밤편지 나오고 있어요."
        a.handle_segment(seg("고마워"))
        assert a.said[-1] in ("천만에요.", "별말씀을요.", "언제든지요.", "도움이 됐다니 다행이에요.")
        a.handle_segment(seg("뉴진스 노래 틀어줘"))
        # 이미 유튜브 탭이 떠 있으니 새 창 대신 그 탭에서 엶 (2026-12-16 영상 2개 뜨던 문제)
        assert any(x[0] == "yt_reuse_tab" and "youtube" in x[2] for x in actions.performed)
        assert not any(x[0] == "open_url" for x in actions.performed)
    finally:
        winctl.FAKE_WINDOWS = None


def test_slow_ai_on_clear_order_goes_to_chat_not_clarify(monkeypatch):
    monkeypatch.setattr(intent_ai, "ask", lambda *a, **k: None)
    a = make()
    a.handle_segment(seg("클로드 메모장에 오늘 할 일 적어줘"))
    assert "못 알아들" not in a.said[-1]   # 되묻지 않고 대화 AI 에게 넘김 (2026-12-14 로그: 늦은 답을 버리고 되물었음)
    assert a.brain.calls
    a2 = make()
    a2.handle_segment(seg("클로드 오늘 할 일 정리하는 방법 알려줘"))
    assert a2.brain.calls


def test_close_reports_truthfully_when_window_stays():
    winctl.FAKE_WINDOWS = [winctl.Win(7, "제목 없음 - 메모장", "notepad.exe")]
    winctl.STILL_OPEN.add(7)
    try:
        a = make()
        a.handle_segment(seg("클로드 메모장 닫아줘"))
        assert "아직 안 닫혔어요" in a.said[-1]
    finally:
        winctl.FAKE_WINDOWS = None
        winctl.STILL_OPEN.clear()


def test_video_seek_speed_and_captions_go_to_youtube_window():
    winctl.FAKE_WINDOWS = [winctl.Win(2, "메모장", "notepad.exe"), winctl.Win(1, "고양이 - YouTube - Chrome", "chrome.exe")]
    try:
        a = make()
        actions.performed.clear()
        a.handle_segment(seg("클로드 30초 뒤로"))
        assert ("win_focus", "고양이 - YouTube - Chrome") in actions.performed
        assert actions.performed.count(("hotkey", ("j",))) == 3
        assert "30초 뒤로" in a.said[-1]
        actions.performed.clear()
        a.handle_segment(seg("되돌려 줘"))
        assert actions.performed.count(("hotkey", ("l",))) == 3
        actions.performed.clear()
        a.handle_segment(seg("클로드 1.5배속으로 해줘"))
        assert actions.performed.count(("hotkey", ("shift", ","))) == 7
        assert actions.performed.count(("hotkey", ("shift", "."))) == 4
        actions.performed.clear()
        a.handle_segment(seg("클로드 자막 켜줘"))
        assert ("hotkey", ("c",)) in actions.performed
    finally:
        winctl.FAKE_WINDOWS = None


def test_video_keys_without_youtube_says_so():
    winctl.FAKE_WINDOWS = [winctl.Win(2, "메모장", "notepad.exe")]
    try:
        a = make()
        actions.performed.clear()
        a.handle_segment(seg("클로드 10초 앞으로"))
        assert not [x for x in actions.performed if x[0] == "hotkey"]
        assert "유튜브 영상 창을 못 찾았어요" in a.said[-1]
    finally:
        winctl.FAKE_WINDOWS = None


def test_browser_and_edit_keys():
    from commands import parse
    cases = {"새 탭 열어": ("ctrl", "t"), "탭 닫아": ("ctrl", "w"), "뒤로 가기": ("alt", "left"),
             "새로고침": ("f5",), "맨 위로": ("home",), "확대해줘": ("ctrl", "="), "글자 작게": ("ctrl", "-"),
             "복사해": ("ctrl", "c"), "붙여넣어": ("ctrl", "v"), "전부 선택해": ("ctrl", "a")}
    for text, keys in cases.items():
        i = parse(text)
        assert i.kind == "hotkey" and tuple(i.params["keys"]) == keys, text
    for k in ("ctrl", "=", "-", "shift", ".", ","):
        assert actions._vk(k) is not None
    assert parse("소리 크게").kind == "volume"
    assert parse("엑셀 켜줘").kind != "hotkey"


def test_ctrl_z_when_nothing_to_undo_but_user_says_execute_undo():
    a = make()
    actions.performed.clear()
    a.handle_segment(seg("클로드 실행 취소"))
    assert ("hotkey", ("ctrl", "z")) in actions.performed


def test_two_orders_in_one_sentence_run_in_order():
    from commands import parse
    i = parse("크롬 열고 네이버 들어가")
    assert i.kind == "multi" and [s[0] for s in i.params["steps"]] == ["open_app", "open_site"]
    i = parse("유튜브 켜고 아이유 노래 틀어줘")
    assert i.kind == "youtube" and i.params["query"] == "아이유 노래"
    i = parse("메모장 켜서 안녕하세요라고 써줘")
    assert [s[0] for s in i.params["steps"]] == ["open_app", "type_text"]
    for t in ("나 오늘 피곤하고 졸려", "공부하고 싶은데 노래 추천해줘", "유튜브에서 고양이 영상 틀어줘", "검색해서 알려줘"):
        assert parse(t).kind != "multi", t
    a = make()
    actions.performed.clear()
    a.handle_segment(seg("클로드 볼륨 줄이고 유튜브 멈춰"))
    assert ("hotkey", ("volume_down",)) in actions.performed
    assert len(a.said) >= 1 and "소리" in a.said[-1]


def test_screen_settings_by_voice():
    from commands import parse
    assert parse("모니터 꺼").kind == "monitor_off"
    assert parse("다크 모드로 바꿔").params == {"on": True}
    assert parse("라이트 모드로").params == {"on": False}
    assert parse("밝기 50으로").params == {"value": 50}
    assert parse("다크 모드가 뭐야").kind == "chat"
    a = make()
    actions.performed.clear()
    a.handle_segment(seg("클로드 다크 모드로 바꿔"))
    assert ("dark_mode", True) in actions.performed and "어두운 모드" in a.said[-1]
    a.handle_segment(seg("되돌려 줘"))
    assert ("dark_mode", False) in actions.performed
    a.handle_segment(seg("클로드 와이파이 꺼줘"))
    assert "와이파이 켜고 끄기는" in a.said[-1]


def test_again_repeats_last_action_and_snap():
    winctl.FAKE_WINDOWS = [winctl.Win(1, "고양이 - YouTube - Chrome", "chrome.exe")]
    try:
        a = make()
        a.handle_segment(seg("클로드 한 번 더"))
        assert "다시 할 게 없어요" in a.said[-1]
        a.handle_segment(seg("클로드 10초 앞으로"))
        actions.performed.clear()
        a.handle_segment(seg("한 번 더"))
        assert ("hotkey", ("l",)) in actions.performed
        actions.performed.clear()
        a.handle_segment(seg("클로드 오른쪽으로 붙여"))
        assert ("hotkey", ("win", "right")) in actions.performed
    finally:
        winctl.FAKE_WINDOWS = None


def test_chat_knows_what_was_just_done(tmp_path, monkeypatch):
    import history
    import brain as brain_mod
    monkeypatch.setattr(history, "items", lambda: [{"at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                                                     "kind": "youtube", "said": "아이유 노래 틀어줘", "title": "아이유 노래"}])
    b = brain_mod.Brain.__new__(brain_mod.Brain)
    b.settings = {}
    note = b._note(False)
    assert "아이유 노래" in note and "방금" in note


def test_common_mishearings_fixed():
    import correct
    assert correct.rule_fix("유튜브 꺼져") == "유튜브 꺼줘"
    assert correct.rule_fix("불이 켜져 있는데") == "불이 켜져 있는데"
    assert correct.rule_fix("넷플렉스 틀어줘") == "넷플릭스 틀어줘"
    assert correct.rule_fix("1.5 배석") == "1.5배속"


def test_ai_tools_for_video_keys_and_screen():
    import intent_ai
    got = intent_ai.to_intents([("video", {"action": "back", "seconds": 20}), ("page_key", {"action": "refresh"}),
                                ("screen", {"action": "dark"}), ("video", {"action": "speed", "speed": 1.4})], "x")
    assert got[0] == ("yt_key", {"keys": ["j"], "times": 2, "say": "20초 뒤로 갔어요."})
    assert got[1][0] == "hotkey" and got[1][1]["keys"] == ["f5"]
    assert got[2] == ("dark_mode", {"on": True})
    assert got[3][0] == "yt_speed" and got[3][1]["steps"] == 5


def test_more_follows_what_was_just_done():
    a = make()
    a.handle_segment(seg("클로드 화면 크게"))
    actions.performed.clear()
    a.handle_segment(seg("조금만 더 크게"))
    assert ("hotkey", ("ctrl", "=")) in actions.performed
    a._last_action = None
    actions.performed.clear()
    a.handle_segment(seg("클로드 좀 더 줄여"))
    assert ("hotkey", ("volume_down",)) in actions.performed


def test_delayed_shutdown_and_close_ask_first_with_time():
    a = make()
    a.handle_segment(seg("클로드 30분 뒤에 컴퓨터 꺼줘"))
    assert "30분 뒤에 컴퓨터를 끌까요" in a.said[-1]
    actions.performed.clear()
    a.handle_segment(seg("응"))
    assert ("power", "shutdown", 1800) in actions.performed
    assert "30분 뒤에" in a.said[-1]
    a.handle_segment(seg("클로드 유튜브 10분 뒤에 꺼줘"))
    assert "10분 뒤에 유튜브 닫을게요" in a.said[-1]
    a._close_timer.cancel()


def test_memo_add_and_read(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path)
    a = make()
    a.handle_segment(seg("클로드 우유 사기 메모해줘"))
    assert "메모했어요" in a.said[-1]
    a.handle_segment(seg("클로드 메모 읽어줘"))
    assert "우유 사기" in a.said[-1]


def test_youtube_app_window_comes_to_front_instead_of_search(monkeypatch):
    import commands
    import winctl
    for s in ("유튜브 앱 창 위로 올려줘", "창 말고 유튜브 앱", "유튜브 앱? 열어 달라고. 지금 재생 중인 유튜브 말이야.",
              "지금 재생 중인 유튜브 띄워줘", "유튜브 앞으로 가져와"):
        it = commands.parse(s)
        assert it.kind == "switch_window" and it.params["name"] == "유튜브", s
    for s, q in (("유튜브에서 고양이 영상 틀어줘", "고양이"), ("유튜브에서 창문 청소 검색해줘", "창문 청소"),
                 ("유튜브 아이유 노래 틀어줘", "아이유 노래")):
        it = commands.parse(s)
        assert it.kind == "youtube" and it.params["query"] == q, s
    assert commands.parse("카톡 창 위로 올려줘").kind == "switch_window"
    assert commands.parse("볼륨 올려줘").kind == "volume"
    tab = winctl.Win(1, "고양이 - YouTube - Chrome", "chrome.exe")
    app = winctl.Win(2, "YouTube", "chrome.exe")
    monkeypatch.setattr(winctl, "windows", lambda: [tab, app])
    a = make()
    actions.performed.clear()
    a.handle_segment(seg("클로드 유튜브 앱 창 위로 올려줘"))
    assert ("win_focus", "YouTube") in actions.performed
    assert not any(p[0] == "open_url" for p in actions.performed)
    assert "유튜브" in a.said[-1]


def test_name_only_does_not_launch_another_assistant():
    import commands
    assert commands.parse("클로드").kind == "wake_only"
    a = make()
    actions.performed.clear()
    a.handle_segment(seg("클로드 클로드"))
    assert not any(p[0] == "launch" for p in actions.performed)


MIXED_LONG = [
    "유희왕 유튜브 창 아래로 내려가 있는 거 이해 줘", "창 말고 유튜브 앱",
    "유튜브 앱? 열어 달라고. 지금 재생 중인 유튜브 말이야.", "아니 유튜브 말고 크롬 창 닫으라고",
    "유튜브에서 보던 거 그거 다시 앞으로 가져와 줘", "카톡 켜져 있는 거 좀 보여 줘",
    "크롬에서 유튜브 틀어 놓은 거 소리 좀 줄여 봐", "디스코드 창이 뒤에 숨었는데 앞으로 꺼내 줘",
    "아까 열었던 그 사이트 다시 띄워 줘", "메모장 말고 워드 켜 줘", "유튜브에서 아이유 노래 찾아서 틀어 줘",
    "유튜브 뮤직 말고 그냥 유튜브로 노래 틀어 줘", "왜 자꾸 크롬을 여는 거야 유튜브 앱이라니까",
]
SHORT_SURE = ["볼륨 올려", "유튜브 꺼줘", "다음 곡", "롤 켜줘", "지금 몇 시야", "유튜브에서 아이유 밤편지 틀어줘",
              "메모장 켜줘", "일시정지", "10초 뒤로", "크롬 닫아줘", "이거 꺼줘", "카톡 창 위로 올려줘", "클로드"]


def test_mixed_long_sentences_go_to_ai_and_short_ones_stay_fast():
    import commands
    for s in MIXED_LONG:
        assert not commands.is_sure(s, commands.parse(s)), s
    for s in SHORT_SURE:
        assert commands.is_sure(s, commands.parse(s)), s


def test_ai_decides_with_recent_talk_and_open_windows(monkeypatch):
    seen = {}

    def fake_ask(text, settings, recent=None, apps=None, timeout=None, active="", windows=None, turns=None, hint=""):
        seen.update(text=text, windows=windows, turns=turns, hint=hint)
        return [("switch_window", {"name": "유튜브"})]
    monkeypatch.setattr(intent_ai, "ready", lambda s: True)
    monkeypatch.setattr(intent_ai, "ask", fake_ask)
    tab = winctl.Win(1, "고양이 - YouTube - Chrome", "chrome.exe")
    app = winctl.Win(2, "YouTube", "chrome.exe")
    talk = winctl.Win(3, "카카오톡", "kakaotalk.exe")
    monkeypatch.setattr(winctl, "windows", lambda: [talk, tab, app])
    a = make()
    a.handle_segment(seg("클로드 볼륨 올려"))
    assert "text" not in seen      # 짧은 말은 AI 없이 바로
    actions.performed.clear()
    a.handle_segment(seg("창 말고 유튜브 앱"))
    assert seen["text"] == "창 말고 유튜브 앱"
    assert "유튜브 (chrome 웹앱 창)" in seen["windows"] and "kakaotalk" in seen["windows"]
    assert any(who == "user" and "볼륨" in said for who, said in seen["turns"])
    assert seen["hint"].startswith("switch_window")
    assert ("win_focus", "YouTube") in actions.performed
    assert not any(p[0] == "open_url" for p in actions.performed)


def test_ai_too_slow_asks_back_with_rule_guess(monkeypatch):
    monkeypatch.setattr(intent_ai, "ready", lambda s: True)
    monkeypatch.setattr(intent_ai, "ask", lambda *a, **k: None)
    app = winctl.Win(2, "YouTube", "chrome.exe")
    monkeypatch.setattr(winctl, "windows", lambda: [app])
    a = make()
    a.handle_segment(seg("클로드 지금 재생 중인 유튜브 띄워줘"))
    assert a.said[-1] == "유튜브 창을 앞으로 가져올까요?"
    actions.performed.clear()
    a.handle_segment(seg("응"))
    assert ("win_focus", "YouTube") in actions.performed
