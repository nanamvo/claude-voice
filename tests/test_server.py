"""서버(두뇌·허브) 시험: 바깥 서비스(받아쓰기·목소리·AI)는 가짜로 바꿔서 돌립니다."""
import asyncio
import json
import time
import os
import sys
import tempfile
from pathlib import Path

import pytest

aiohttp = pytest.importorskip("aiohttp")
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "server"
TOKEN = "test-token-abc"


@pytest.fixture()
def hubmod(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CLAUDE_VOICE_DATA", d)
    for n in ("GEMINI_API_KEY", "DEEPGRAM_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(n, raising=False)
    sys.path.insert(0, str(SERVER))
    sys.path.insert(0, str(ROOT / "app"))
    import importlib
    import hub
    importlib.reload(hub)
    yield hub
    sys.path.remove(str(SERVER))


def make(hubmod, ai=None):
    calls = {"ai": []}

    def fake_ai(system, msgs):
        calls["ai"].append(msgs[-1]["content"])
        return ai(msgs) if ai else "네, 말씀하세요."

    async def fake_tts(text):
        return b"ID3fake"

    async def fake_stt(data, mime, session, extra=None):
        return data.decode("utf-8", "ignore").strip("\x00 ")

    h = hubmod.Hub(TOKEN, ai=fake_ai, stt=fake_stt, tts=fake_tts)
    return h, calls


async def _client(h, hubmod):
    c = TestClient(TestServer(hubmod.make_app(h)))
    await c.start_server()
    return c


async def _join(c, role="web", token=TOKEN):
    ws = await c.ws_connect("/ws")
    await ws.send_str(json.dumps({"t": "hello", "token": token, "role": role, "name": "t"}))
    return ws


async def _until(ws, kind, limit=20):
    got = []
    for _ in range(limit):
        m = json.loads((await asyncio.wait_for(ws.receive(), 5)).data)
        got.append(m)
        if m["t"] == kind:
            return got
    raise AssertionError(f"{kind} 안 옴: {got}")


def replies(msgs):
    return [m["text"] for m in msgs if m["t"] == "reply"]


def run(coro):
    return asyncio.run(coro)


def test_wrong_token_denied(hubmod):
    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            ws = await _join(c, token="nope")
            m = json.loads((await ws.receive()).data)
            assert m["t"] == "denied"
            assert not h.clients
        finally:
            await c.close()
    run(go())


def test_say_chat_and_voice(hubmod):
    async def go():
        h, calls = make(hubmod)
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "오늘 기분 어때"}))
            got = await _until(ws, "idle")
            assert any(m["t"] == "heard" and m["text"] == "오늘 기분 어때" for m in got)
            assert replies(got) == ["네, 말씀하세요."]
            assert any(m["t"] == "voice" for m in got)
            assert calls["ai"] == ["오늘 기분 어때"]
        finally:
            await c.close()
    run(go())


def test_play_when_pc_off_gives_link_here(hubmod):
    """실제 문장 '님도 하셈 부거 나옴 틀어줘'를 PC 가 꺼졌을 때 휴대폰에서 말하면: 누를 수 있는 유튜브 링크를 줌."""
    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "님도 하셈 부거 나옴 틀어줘"}))
            got = await _until(ws, "idle")
            links = [m for m in got if m["t"] == "link"]
            assert len(links) == 1, got
            assert links[0]["url"].startswith("https://www.youtube.com/results?search_query=")
            assert "%EB%B6%80%EA%B1%B0" in links[0]["url"]          # '부거'가 주소에 들어감
            assert any("링크" in r for r in replies(got)), replies(got)
        finally:
            await c.close()
    run(go())


def test_here_link_only_for_safe_things():
    from server_brain import _here_link
    assert _here_link("open_app", {"name": "마크"}, "마크 켜줘") is None       # 게임 켜기는 링크 없음
    assert _here_link("open_site", {"name": "x", "url": "javascript:alert(1)"}, "x 열어") is None
    assert _here_link("open_site", {"name": "naver.com", "url": "https://naver.com"}, "naver com 열어")["url"] == "https://naver.com"
    assert _here_link("youtube", {"query": "아이유 노래", "play": True}, "아이유 노래 틀어줘")["url"].endswith("%EB%85%B8%EB%9E%98")


def test_pc_command_when_pc_off(hubmod):
    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "유튜브 일시정지해 줘"}))
            got = await _until(ws, "idle")
            assert any("PC가 꺼져" in r for r in replies(got)), replies(got)
        finally:
            await c.close()
    run(go())


def test_pc_command_forwarded(hubmod):
    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            pc = await _join(c, role="pc")
            await _until(pc, "welcome")
            web_ = await _join(c)
            await _until(web_, "welcome")

            async def pc_side():
                while True:
                    m = json.loads((await pc.receive()).data)
                    if m["t"] == "run":
                        assert "일시정지" in m["text"]
                        await pc.send_str(json.dumps({"t": "done", "id": m["id"], "said": ["멈췄어요."]}))
                        return
            task = asyncio.create_task(pc_side())
            await web_.send_str(json.dumps({"t": "say", "text": "유튜브 일시정지해 줘"}))
            got = await _until(web_, "idle")
            await task
            assert "멈췄어요." in replies(got)
        finally:
            await c.close()
    run(go())


def test_memo_add_then_read_survives_restart(hubmod):
    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "우유 사기 기억해 둬"}))
            got = await _until(ws, "idle")
            assert replies(got)
        finally:
            await c.close()
        memo = Path(os.environ["CLAUDE_VOICE_DATA"]) / "memo.txt"
        assert "우유" in memo.read_text(encoding="utf-8")
    run(go())


def test_reminder_rings_on_web(hubmod):
    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await h._due({"label": "회의", "kind": "reminder"})
            got = await _until(ws, "voice")
            assert any(m["t"] == "notify" and "회의" in m["text"] for m in got)
        finally:
            await c.close()
    run(go())


def test_audio_goes_through_stt(hubmod):
    async def go():
        h, calls = make(hubmod)
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "audio", "mime": "audio/webm"}))
            await ws.send_bytes("안녕 반가워".encode() + b"\x00" * 1000)
            got = await _until(ws, "idle")
            assert any(m["t"] == "heard" and m["text"] == "안녕 반가워" for m in got)
        finally:
            await c.close()
    run(go())


def test_keys_api_needs_token_and_never_echoes(hubmod):
    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            r = await c.get("/api/keys")
            assert r.status == 401
            r = await c.post("/api/keys", json={"name": "GEMINI_API_KEY", "value": "secret-value-123"},
                             headers={"Authorization": "Bearer " + TOKEN})
            body = await r.text()
            assert r.status == 200 and "secret-value-123" not in body
            assert json.loads(body)["GEMINI_API_KEY"] is True
            r = await c.post("/api/keys", json={"name": "EVIL", "value": "x"},
                             headers={"Authorization": "Bearer " + TOKEN})
            assert r.status == 400
        finally:
            await c.close()
    run(go())


def test_static_and_health(hubmod):
    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            for path in ("/", "/sw.js", "/manifest.webmanifest", "/static/app.js", "/healthz"):
                r = await c.get(path)
                assert r.status == 200, path
        finally:
            await c.close()
    run(go())


def test_alternate_merges_same_side():
    sys.path.insert(0, str(SERVER))
    import services
    out = services._alternate([{"role": "assistant", "content": "a"}, {"role": "user", "content": "b"},
                               {"role": "user", "content": "c"}])
    assert out == [{"role": "user", "content": "b\nc"}]


def test_pc_link_end_to_end(hubmod, monkeypatch):
    """진짜 PC 손님(server_link.Link)이 서버에 붙어서 부탁을 처리하고 말을 돌려보냄."""
    import server_link
    monkeypatch.setenv("CLAUDE_SERVER_TOKEN", TOKEN)

    class FakeBot:
        _remote = None
        heard = []

        def _stt_terms(self):
            return ["유희왕 마스터 듀얼", "더즈랜드"]

        def handle_text(self, text, follow_up):
            self.heard.append(text)
            self._remote.append("유튜브 멈췄어요.")

    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        bot = FakeBot()
        link = server_link.Link(bot, f"http://127.0.0.1:{c.port}")
        try:
            assert link.start()
            for _ in range(100):
                if h.pc is not None:
                    break
                await asyncio.sleep(0.05)
            assert h.pc is not None
            for _ in range(100):
                if h.brain.names:
                    break
                await asyncio.sleep(0.05)
            assert h.brain.names == ["유희왕 마스터 듀얼", "더즈랜드"]
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "유튜브 일시정지해 줘"}))
            got = await _until(ws, "idle")
            assert "유튜브 멈췄어요." in replies(got)
            assert bot.heard and "일시정지" in bot.heard[0]
            assert bot._remote is None
        finally:
            link.stop()
            await c.close()
    run(go())


def test_ws_url_forms():
    sys.path.insert(0, str(ROOT / "app"))
    import server_link
    assert server_link.ws_url("https://a.b/") == "wss://a.b/ws"
    assert server_link.ws_url("http://1.2.3.4:8787") == "ws://1.2.3.4:8787/ws"
    assert server_link.ws_url("") == ""


def test_recall_today_sends_todays_turns(hubmod):
    seen = {}

    def ai(msgs):
        return "오늘은 우유 메모를 하셨어요."

    async def go():
        h, calls = make(hubmod, ai=ai)
        orig = h.brain.ask_ai

        def spy(system, msgs):
            seen["system"] = system
            return orig(system, msgs)
        h.brain.ask_ai = spy
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            for t in ("우유 사기 기억해 둬", "오늘 뭐 했어"):
                await ws.send_str(json.dumps({"t": "say", "text": t}))
                got = await _until(ws, "idle")
            assert "오늘은 우유" in replies(got)[0]
            assert "우유" in seen["system"] and "오늘 나눈 대화" in seen["system"]
        finally:
            await c.close()
    run(go())


def test_no_ai_key_message(hubmod):
    async def go():
        h, _ = make(hubmod, ai=lambda msgs: "")
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "심심해"}))
            got = await _until(ws, "idle")
            assert "키" in replies(got)[0]
        finally:
            await c.close()
    run(go())


def test_long_answer_voiced_per_sentence(hubmod):
    said = []

    async def go():
        h, _ = make(hubmod, ai=lambda m: "오늘은 우유 메모를 하셨어요. 그리고 3시에 치과 알림이 있어요! 더 필요하신 거 있으세요?")

        async def tts(t):
            said.append(t)
            return b"ID3"
        h.tts = tts
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "오늘 어땠어"}))
            got = await _until(ws, "idle")
            assert len([m for m in got if m["t"] == "voice"]) == 3
            assert said[0] == "오늘은 우유 메모를 하셨어요."
            assert len(replies(got)) == 1
        finally:
            await c.close()
    run(go())


def test_missed_reminder_delivered_on_reconnect(hubmod):
    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            await h._due({"label": "약속", "kind": "reminder"})   # 아무도 안 붙어 있음
            ws = await _join(c)
            got = await _until(ws, "voice")
            assert any(m["t"] == "notify" and "약속" in m["text"] for m in got)
            assert any("놓친 알림" in r for r in replies(got))
            ws2 = await _join(c)
            got2 = await _until(ws2, "status")
            assert not any(m["t"] == "notify" for m in got2)
        finally:
            await c.close()
    run(go())


def test_streamed_answer_speaks_first_sentence_early(hubmod):
    import threading
    gate = threading.Event()

    def stream(system, msgs):
        yield "네, 오늘 "
        yield "날씨가 맑아요. "
        gate.wait(5)          # 첫 문장을 말하기 전엔 둘째 문장이 오지 않음
        yield "우산은 필요 없어요."

    async def go():
        h, _ = make(hubmod)
        h.brain.ask_stream = stream
        spoken = []

        async def tts(t):
            spoken.append(t)
            gate.set()
            return b"ID3"
        h.tts = tts
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "오늘 날씨 어때"}))
            got = await _until(ws, "idle")
            reps = [m for m in got if m["t"] == "reply"]
            assert [r["text"] for r in reps] == ["네, 오늘 날씨가 맑아요.", "우산은 필요 없어요."]
            assert reps[0]["group"] == reps[1]["group"]
            assert spoken[0] == "네, 오늘 날씨가 맑아요."
            assert h.brain.last_reply == "네, 오늘 날씨가 맑아요. 우산은 필요 없어요."
        finally:
            await c.close()
    run(go())


def test_weather_answer_from_server(hubmod):
    sys.path.insert(0, str(SERVER))
    import weather

    def fake_get(url):
        if "geocoding" in url:
            return {"results": [{"latitude": 35.1, "longitude": 129.0, "name": "부산"}]}
        return {"current": {"temperature_2m": 3.4, "weather_code": 0},
                "daily": {"weather_code": [0, 61, 3], "temperature_2m_max": [7.2, 5, 6],
                          "temperature_2m_min": [-1.6, 1, 0], "precipitation_probability_max": [10, 80, 20]}}
    assert weather.answer("부산 날씨 어때", get=fake_get) == "부산은 지금 3도이고 맑아요. 오늘은 최고 7도, 최저 -2도예요."
    assert "우산을 챙기세요" in weather.answer("내일 비 와?", get=fake_get)
    assert "내일은 비가 와요" in weather.answer("내일 비 와?", get=fake_get)

    async def go():
        h, calls = make(hubmod)
        h.brain.weather = lambda t: weather.answer(t, get=fake_get)
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "오늘 날씨 어때"}))
            got = await _until(ws, "idle")
            assert "맑아요" in replies(got)[0] and not calls["ai"]
        finally:
            await c.close()
    run(go())


def test_weather_wind_feel_and_dust(hubmod):
    sys.path.insert(0, str(SERVER))
    import weather
    urls = []

    def fake_get(url):
        urls.append(url)
        if "air-quality" in url:
            return {"current": {"pm10": 95.0, "pm2_5": 30.0}}
        return {"current": {"temperature_2m": 2.0, "apparent_temperature": -3.4, "weather_code": 0},
                "daily": {"weather_code": [0, 0, 0], "temperature_2m_max": [6, 5, 6], "temperature_2m_min": [-2, 1, 0],
                          "precipitation_probability_max": [0, 0, 0], "wind_speed_10m_max": [10.4, 2.1, 5]}}
    a = weather.answer("밖에 쌀쌀해?", get=fake_get)
    assert "체감은 -3도예요" in a and "초속 10미터" in a
    assert weather.answer("미세먼지 어때", get=fake_get) == "서울 미세먼지는 지금 '나쁨'이에요. 나가실 때 마스크를 챙기세요."
    assert "air-quality" in urls[-1] and "forecast" not in urls[-1]
    assert "바람은 초속 2미터 정도로 약해요" in weather.answer("내일 바람 많이 불어?", get=fake_get)
    both = weather.answer("오늘 날씨랑 미세먼지 알려 줘", get=fake_get)
    assert "맑아요" in both and "미세먼지는 지금 '나쁨'" in both
    assert weather.dust_grade(20, 10) == "좋음" and weather.dust_grade(40, 40) == "나쁨" and weather.dust_grade(None, None) == ""
    for s in ("미세먼지 어때", "바람 많이 불어?", "쌀쌀해?", "마스크 써야 돼?", "공기 질 어때"):
        assert weather.asks_weather(s), s
    assert weather.place_in("바람 많이 불어?") == "" and weather.place_in("부산 미세먼지 어때") == "부산"


def test_web_question_goes_to_pc_when_no_search(hubmod):
    async def go():
        h, calls = make(hubmod)
        c = await _client(h, hubmod)
        try:
            pc = await _join(c, role="pc")
            await _until(pc, "welcome")
            web_ = await _join(c)
            await _until(web_, "welcome")

            async def pc_side():
                while True:
                    m = json.loads((await pc.receive()).data)
                    if m["t"] == "run":
                        await pc.send_str(json.dumps({"t": "done", "id": m["id"], "said": ["삼성전자는 지금 10만 원이에요."]}))
                        return
            task = asyncio.create_task(pc_side())
            await web_.send_str(json.dumps({"t": "say", "text": "삼성전자 주가 얼마야"}))
            got = await _until(web_, "idle")
            await task
            assert "10만 원" in replies(got)[0]
        finally:
            await c.close()
    run(go())


def test_web_question_without_pc_is_honest(hubmod):
    seen = {}

    async def go():
        h, _ = make(hubmod)
        orig = h.brain.ask_ai
        h.brain.ask_ai = lambda s, m: (seen.setdefault("s", s), orig(s, m))[1]
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "뉴스 알려줘"}))
            await _until(ws, "idle")
            assert "웹 검색을 못 해" in seen["s"]
        finally:
            await c.close()
    run(go())


def test_server_sentences_pick_right_job(hubmod):
    """실제로 휴대폰에서 할 법한 말(뭉개·줄임말 포함)을 서버가 맞는 일로 고르는지."""
    import server_brain
    import weather
    from correct import local_fix
    import commands
    bad = []
    for line in (ROOT / "tests" / "data_server_ko.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        s, want = line.rsplit("|", 1)
        b = server_brain.Brain(lambda sy, m: "네", None, lambda: True, weather=lambda t: "맑아요")
        t = local_fix(s)
        kind = commands.parse(t).kind
        if kind == "chat":
            kind = b._chat_kind(t)
        got = kind if kind in server_brain.SERVER_KINDS else "pc"
        if got != want:
            bad.append(f"{s!r} -> {t!r}: 기대 {want}, 실제 {got}")
    assert not bad, "\n".join(bad)


def test_schedule_question_gets_reminders(hubmod):
    import server_brain
    seen = {}

    class R:
        def upcoming(self):
            return [{"due": "2026-12-17T09:00:00", "label": "치과"}]
    b = server_brain.Brain(lambda sy, m: (seen.setdefault("s", sy), "내일 9시에 치과 알림이 있어요.")[1], R(), lambda: False)
    res = b.handle("오늘 일정 뭐야")
    assert "치과" in seen["s"] and "캘린더" in seen["s"]
    assert res.say == ["내일 9시에 치과 알림이 있어요."]


def test_claude_stream_continues_after_search_pause(hubmod, monkeypatch):
    """웹 검색으로 잠깐 멈춰도(pause_turn) 이어 받고, 글 덩어리 사이는 줄을 바꿔 문장이 안 붙게."""
    import services
    from types import SimpleNamespace as NS
    rounds = [
        (["찾아보니"], "pause_turn"),
        (["삼성전자는 10만 원이에요.", "어제보다 올랐어요."], "end_turn"),
    ]
    sent = []

    class Stream:
        def __init__(self, blocks, stop):
            self.blocks, self.stop = blocks, stop

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            for b in self.blocks:
                yield NS(type="content_block_start", content_block=NS(type="text"))
                yield NS(type="content_block_delta", delta=NS(type="text_delta", text=b))

        def get_final_message(self):
            return NS(stop_reason=self.stop, content=[])

    class Client:
        class beta:
            class messages:
                @staticmethod
                def stream(**kw):
                    sent.append(kw)
                    return Stream(*rounds.pop(0))
    monkeypatch.setattr(services, "_claude", lambda: Client)
    out = "".join(services._claude_stream("sys", [{"role": "user", "content": "삼성 주가"}], True))
    assert out == "찾아보니\n삼성전자는 10만 원이에요.\n어제보다 올랐어요."
    assert len(sent) == 2 and sent[0]["tools"][0]["type"] == "web_search_20260318"
    assert sent[0]["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in sent[0]["betas"]
    assert sent[1]["messages"][-1]["role"] == "assistant"


def _decrypt_like_phone(body, ua_key, auth):
    """휴대폰 쪽에서 푸는 방법 (RFC 8291) — 서버 암호화가 맞는지 확인용."""
    import hashlib
    import hmac
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    h = lambda k, d: hmac.new(k, d, hashlib.sha256).digest()  # noqa: E731
    salt, idlen = body[:16], body[20]
    as_pub, ct = body[21:21 + idlen], body[21 + idlen:]
    ua_pub = ua_key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    secret = ua_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    ikm = h(h(auth, secret), b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")
    prk = h(salt, ikm)
    pt = AESGCM(h(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]).decrypt(
        h(prk, b"Content-Encoding: nonce\x00\x01")[:12], ct, None)
    assert pt.endswith(b"\x02")
    return pt[:-1]


def test_webpush_encrypt_and_vapid(hubmod, tmp_path):
    import webpush
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    ua = ec.generate_private_key(ec.SECP256R1())
    pub = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    auth = b"0123456789abcdef"
    body = webpush.encrypt("알림이에요. 치과.".encode(), webpush.b64u(pub), webpush.b64u(auth))
    assert _decrypt_like_phone(body, ua, auth).decode() == "알림이에요. 치과."

    v = webpush.VapidKey(tmp_path / "vapid.pem")
    assert webpush.VapidKey(tmp_path / "vapid.pem").public == v.public     # 다시 켜도 같은 키
    hdr = v.header("https://fcm.googleapis.com/fcm/send/abc", "https://claude.example")
    t, k = hdr.split(", k=")
    head, claims, sig = t[len("vapid t="):].split(".")
    c = json.loads(webpush.unb64u(claims))
    assert c["aud"] == "https://fcm.googleapis.com" and c["sub"] == "https://claude.example"
    raw = webpush.unb64u(sig)
    key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), webpush.unb64u(k))
    key.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
               f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))

    assert webpush.allowed_endpoint("https://fcm.googleapis.com/fcm/send/x")
    assert webpush.allowed_endpoint("https://web.push.apple.com/abc")
    assert not webpush.allowed_endpoint("https://evil.example/fcm.googleapis.com")
    assert not webpush.allowed_endpoint("http://fcm.googleapis.com/x")
    assert not webpush.allowed_endpoint("https://169.254.169.254/latest")


def test_push_subscribe_and_alert_when_app_closed(hubmod):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    import webpush
    ua = ec.generate_private_key(ec.SECP256R1())
    pub = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/test1",
           "keys": {"p256dh": webpush.b64u(pub), "auth": webpush.b64u(b"0123456789abcdef")}}

    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            r = await c.get("/api/push/key")
            assert r.status == 401
            auth = {"Authorization": "Bearer " + TOKEN}
            r = await c.get("/api/push/key", headers=auth)
            assert len(webpush.unb64u((await r.json())["key"])) == 65
            bad = dict(sub, endpoint="https://internal.example/x")
            assert (await c.post("/api/push/sub", json={"sub": bad}, headers=auth)).status == 400
            assert (await c.post("/api/push/sub", json={"sub": sub}, headers=auth)).status == 200
            assert [s["endpoint"] for s in h.pusher.subs()] == [sub["endpoint"]]

            sent = []

            async def fake_send(session, title, text):
                sent.append((title, text))
                return 1
            h.pusher.send = fake_send
            await h._due({"label": "치과", "kind": "reminder"})      # 웹 앱이 하나도 안 붙어 있을 때
            assert sent == [("클로드", "알림이에요. 치과.")]

            assert (await c.post("/api/push/sub", json={"off": True, "sub": sub}, headers=auth)).status == 200
            assert h.pusher.subs() == []
        finally:
            await c.close()
    run(go())


def test_live_stt_streams_partials_and_answers(hubmod):
    """말하는 동안 조각을 실시간 받아쓰기로 흘려 보내고, 받아쓰는 글자를 보여 주고, 끝나면 바로 대답."""
    fed = []

    class FakeLive:
        def __init__(self, session, mime, extra, on_partial):
            self.on_partial = on_partial

        async def start(self):
            pass

        async def feed(self, chunk):
            fed.append(chunk)
            await self.on_partial("몇 시")

        async def finish(self):
            return "지금 몇 시야"

        async def close(self):
            pass

    async def go():
        h, calls = make(hubmod)
        h.live = FakeLive
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "audio_start", "mime": "audio/webm"}))
            await ws.send_bytes(b"a" * 500)
            got = await _until(ws, "partial")
            assert got[-1]["text"] == "몇 시" and got[-1]["hold"] > 0   # 말 끝 짐작 (얼마나 더 기다릴지)
            await ws.send_bytes(b"b" * 500)
            await ws.send_str(json.dumps({"t": "audio_end"}))
            got = await _until(ws, "idle")
            heard = [m["text"] for m in got if m["t"] == "heard"]
            assert heard == ["지금 몇 시야"] and "시" in replies(got)[0]
            assert fed == [b"a" * 500, b"b" * 500]
        finally:
            await c.close()
    run(go())


def test_live_stt_falls_back_to_whole_recording(hubmod):
    """실시간 받아쓰기가 연결 안 되면 모아 둔 녹음으로 한 번에 받아씀."""
    class BrokenLive:
        def __init__(self, *a):
            pass

        async def start(self):
            raise ConnectionError("no")

    async def go():
        h, _ = make(hubmod)
        h.live = BrokenLive
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "audio_start", "mime": "audio/webm"}))
            await ws.send_bytes("메모 뭐 있어".encode() + b"\x00" * 900)
            await ws.send_str(json.dumps({"t": "audio_end"}))
            got = await _until(ws, "idle")
            assert [m["text"] for m in got if m["t"] == "heard"] == ["메모 뭐 있어"]
        finally:
            await c.close()
    run(go())


def test_live_stt_client_against_fake_deepgram(hubmod, monkeypatch):
    """Deepgram 실시간 주소 대신 가짜 서버로: 중간 글자, 확정 글자, Finalize 처리."""
    import aiohttp
    from aiohttp import web as aweb
    import services
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test")
    got_auth, got_audio, got_ctrl = [], [], []

    async def dg(request):
        got_auth.append(request.headers.get("Authorization"))
        assert request.query.get("language") == "ko" and "YouTube" in request.query.getall("keyterm")
        ws = aweb.WebSocketResponse()
        await ws.prepare(request)

        def res(text, final, fin=False):
            return json.dumps({"type": "Results", "is_final": final, "from_finalize": fin,
                               "channel": {"alternatives": [{"transcript": text}]}})
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.BINARY:
                got_audio.append(msg.data)
                if len(got_audio) == 1:
                    await ws.send_str(res("유튜브", False))
                    await ws.send_str(res("유튜브 틀어", True))
            else:
                got_ctrl.append(json.loads(msg.data)["type"])
                if got_ctrl[-1] == "Finalize":
                    await ws.send_str(res("줘", True, fin=True))
                elif got_ctrl[-1] == "CloseStream":
                    break
        return ws

    async def go():
        app = aweb.Application()
        app.router.add_get("/v1/listen", dg)
        srv = TestServer(app)
        await srv.start_server()
        partials = []

        async def on_partial(t):
            partials.append(t)
        async with aiohttp.ClientSession() as s:
            live = services.LiveSTT(s, "audio/webm", ["YouTube"], on_partial,
                                    url=str(srv.make_url("/v1/listen")).replace("http", "ws"))
            await live.start()
            await live.feed(b"x" * 100)
            await asyncio.sleep(0.2)
            text = await live.finish()
        await srv.close()
        assert text == "유튜브 틀어 줘"
        assert partials == ["유튜브"] and got_auth == ["Token test"]
        assert got_ctrl[:2] == ["Finalize", "CloseStream"] and got_audio == [b"x" * 100]
    run(go())


def test_pc_memo_and_reminder_shared_with_server(hubmod, monkeypatch):
    """PC 에서 한 메모가 서버 기억에 들어가 휴대폰에서도 보이고, 되물음도 서버가 이어서, 알림은 PC 에서도 울림."""
    import server_link
    monkeypatch.setenv("CLAUDE_SERVER_TOKEN", TOKEN)
    rang = []

    class FakeBot:
        _remote = None

        def _stt_terms(self):
            return []

        def _on_reminder(self, item, late=False):
            rang.append(item)

    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        bot = FakeBot()
        link = server_link.Link(bot, f"http://127.0.0.1:{c.port}")
        loop = asyncio.get_running_loop()
        try:
            assert link.start()
            for _ in range(100):
                if link.online:
                    break
                await asyncio.sleep(0.05)
            said = await loop.run_in_executor(None, link.ask, "메모해 우유 사기")
            assert said and "우유" in said[0]
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "메모 뭐 있어"}))
            got = await _until(ws, "idle")
            assert any("우유" in r for r in replies(got))      # 휴대폰에서도 보임

            said = await loop.run_in_executor(None, link.ask, "알림 맞춰줘")
            assert said and link.server_pending                  # 서버가 '언제?' 되물음
            said = await loop.run_in_executor(None, link.ask, "10분 뒤에")
            assert said and not link.server_pending
            assert h.reminders.upcoming()

            await h._due({"label": "우유 사기", "kind": "reminder"})
            for _ in range(50):
                if rang:
                    break
                await asyncio.sleep(0.05)
            assert rang == [{"kind": "reminder", "label": "우유 사기"}]
        finally:
            link.stop()
            await c.close()
    run(go())


def test_pc_ask_returns_none_when_offline():
    sys.path.insert(0, str(ROOT / "app"))
    import server_link
    link = server_link.Link(object(), "https://x.example")
    assert link.ask("메모 뭐 있어") is None
    assert "memo_add" in server_link.SHARED_KINDS and "youtube" not in server_link.SHARED_KINDS


def test_turns_shared_between_pc_and_phone(hubmod, monkeypatch):
    """PC 에서 나눈 말은 서버 기록으로, 휴대폰에서 나눈 말은 PC 기억으로."""
    import server_link
    import convo_memory
    monkeypatch.setenv("CLAUDE_SERVER_TOKEN", TOKEN)

    class FakeBot:
        _remote = None
        settings = {}
        _turns = []

        def _stt_terms(self):
            return []
    took = []
    monkeypatch.setattr(convo_memory, "add", lambda who, text, settings=None, _orig=convo_memory.add:
                        (took.append((who, text)), _orig(who, text, settings))[1])

    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        bot = FakeBot()
        link = server_link.Link(bot, f"http://127.0.0.1:{c.port}")
        try:
            assert link.start()
            for _ in range(100):
                if link.online:
                    break
                await asyncio.sleep(0.05)
            link.share_turn("user", "롤 켜 줘")
            link.share_turn("me", "롤 켰어요.")
            for _ in range(200):
                if ("assistant", "롤 켰어요.") in took:
                    break
                await asyncio.sleep(0.05)
            assert ("user", "롤 켜 줘") in took and ("assistant", "롤 켰어요.") in took
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "고마워"}))
            await _until(ws, "idle")
            for _ in range(200):
                if ("user", "고마워") in bot._turns and bot._turns[-1][0] == "me":   # PC 쪽 스레드가 두 마디를 다 넣을 때까지
                    break
                await asyncio.sleep(0.05)
            assert ("user", "고마워") in bot._turns and bot._turns[-1][0] == "me"
        finally:
            link.stop()
            await c.close()
    run(go())


def test_slang_meaning_reaches_server_chat_only_at_word_start(hubmod):
    """'트롤'의 '롤'·'갱신'의 '갱'은 은어로 안 봄. 진짜 은어면 뜻을 AI 에게 알려 줌 (따라 쓰지는 않게)."""
    import server_brain
    from colloquial import glossary_hint
    assert glossary_hint("이번 판 트롤 때문에 졌어") == "트롤=일부러 망치는 사람"
    assert glossary_hint("갱신 해 줘") == "" and glossary_hint("힐링 음악 틀어") == ""
    assert "롤=" in glossary_hint("롤을 하자")
    seen = []
    b = server_brain.Brain(lambda system, msgs: (seen.append(system), "그러게요, 답답하셨겠어요.")[1])
    b.handle("아 오늘 진짜 킹받네")
    assert seen and "킹받네=약 오름" in seen[-1] and "따라 쓰지 말 것" in seen[-1]
    b.handle("점심 뭐 먹지")
    assert "줄임말·은어 뜻" not in seen[-1]


def test_server_clock_is_korean_time():
    """서버 이미지는 시간대 파일이 없어도 한국 시간이 되게 TZ=KST-9 로 둠."""
    import subprocess
    out = subprocess.run([sys.executable, "-c", "import time;print(time.localtime().tm_gmtoff)"],
                         env={**os.environ, "TZ": "KST-9"}, capture_output=True, text=True).stdout.strip()
    assert out == "32400"
    for f in ("Dockerfile", "fly.toml"):
        assert "KST-9" in (SERVER / f).read_text(encoding="utf-8")


def test_stt_hints_from_what_jihun_just_said(hubmod):
    """방금 직접 말한 드문 낱말을 다음 받아쓰기 힌트로 (대답 글은 안 넣음)."""
    import server_brain
    import convo_memory
    b = server_brain.Brain(lambda s, m: "네.")
    b.names = ["디스코드"]
    convo_memory.add("user", "님도 하셈 부거 나옴 영상 틀어줘")
    convo_memory.add("assistant", "비밀정보영상 찾아볼게요")
    convo_memory.add("user", "지금 유희왕 마스터듀얼 켜 줘")
    t = b.stt_terms()
    assert "유희왕" in t and "마스터듀얼" in t and "부거" in t and "디스코드" in t
    assert t.index("유희왕") < t.index("부거") < t.index("디스코드")   # 최근 말 먼저, 이름은 뒤
    assert "비밀정보영상" not in t and "지금" not in t and "틀어줘" not in t and "켜" not in t
    assert len(t) == len(set(t))


def test_pair_new_device_with_six_digits(hubmod, monkeypatch):
    """연결된 기기에서 6자리 번호 -> 새 기기가 번호로 열쇠를 받음. 한 번만, 5분, 틀리면 막힘."""
    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        auth = {"Authorization": "Bearer " + TOKEN}
        try:
            assert (await c.post("/api/pair/new")).status == 401          # 열쇠 없이 번호 못 받음
            code = (await (await c.post("/api/pair/new", headers=auth)).json())["code"]
            assert len(code) == 6 and code.isdigit()
            r = await c.post("/api/pair", json={"code": code})
            assert r.status == 200 and (await r.json())["token"] == TOKEN
            assert (await c.post("/api/pair", json={"code": code})).status == 401   # 두 번은 안 됨
            # 시간 지난 번호
            code = (await (await c.post("/api/pair/new", headers=auth)).json())["code"]
            h._pair[code] = 0
            assert (await c.post("/api/pair", json={"code": code})).status == 401
            # 틀린 번호를 계속 넣으면 잠깐 막힘 (맞는 번호도)
            code = (await (await c.post("/api/pair/new", headers=auth)).json())["code"]
            wrong = "000000" if code != "000000" else "111111"
            h._pair_fails.clear()
            for _ in range(5):
                await c.post("/api/pair", json={"code": wrong})
            assert (await c.post("/api/pair", json={"code": code})).status == 429
        finally:
            await c.close()
    monkeypatch.setattr(asyncio, "sleep", _fast_sleep(asyncio.sleep))
    run(go())


def _fast_sleep(orig):
    async def s(sec, *a, **k):
        return await orig(min(sec, 0.01), *a, **k)
    return s


def test_next_sentence_voice_starts_without_waiting(hubmod):
    """둘째 문장 목소리는 첫 문장 목소리가 끝나길 기다리지 않고 만들기 시작. 보내는 순서는 그대로."""
    def stream(system, msgs):
        yield "첫 문장이에요. "
        yield "둘째 문장이에요."

    async def go():
        h, _ = make(hubmod)
        h.brain.ask_stream = stream
        second_started = asyncio.Event()
        overlapped = []

        async def tts(t):
            if t.startswith("둘째"):
                second_started.set()
                return b"ID3two"
            try:
                await asyncio.wait_for(second_started.wait(), 2)
                overlapped.append(True)
            except asyncio.TimeoutError:
                overlapped.append(False)
            return b"ID3one"
        h.tts = tts
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "아무 얘기나 해 줘"}))
            got = await _until(ws, "idle")
            voices = [m for m in got if m["t"] == "voice"]
            assert overlapped == [True]
            import base64
            assert [base64.b64decode(v["mp3"]) for v in voices] == [b"ID3one", b"ID3two"]
        finally:
            await c.close()
    run(go())


def test_short_replies_reuse_voice(hubmod, monkeypatch):
    """짧은 대답 목소리는 한 번만 만들고 다시 씀. 긴 문장은 매번 새로."""
    import sys as _s
    import types
    import services
    made = []

    class Com:
        def __init__(self, text, *a, **k):
            made.append(text)

        async def stream(self):
            yield {"type": "audio", "data": b"mp3:" + made[-1].encode()}
    monkeypatch.setitem(_s.modules, "edge_tts", types.SimpleNamespace(Communicate=Com))
    services._SPOKEN.clear()

    async def go():
        a = await services.speak("알겠어요.")
        b = await services.speak("알겠어요.")
        long = "오늘은 오후 세 시에 회의가 있고 저녁 일곱 시에 약속이 있어요."
        await services.speak(long)
        await services.speak(long)
        return a, b
    a, b = run(go())
    assert a == b and made.count("알겠어요.") == 1 and len(made) == 3


def test_short_turns_end_or_wait_without_ai(hubmod):
    """'됐어'·'ㅇㅋ'는 AI 를 안 부르고 대화를 끝냄. 비서가 물어본 뒤의 '응'은 대답이라 AI 로. '잠깐만'은 말없이 더 들음."""
    import server_brain
    calls = []
    b = server_brain.Brain(lambda s, m: (calls.append(m[-1]["content"]), "내일 비 소식이 있어요.")[1])
    r = b.handle("아니 됐어")
    assert r.end and r.say == ["네."] and not calls
    r = b.handle("ㅇㅋ")
    assert r.end and not r.say and not calls
    r = b.handle("클로드 잠깐만요")
    assert r.wait and not r.end and not r.say and not calls
    b.last_reply = "우산 챙겨 드릴까요?"
    r = b.handle("응")
    assert not r.end and calls == ["응"]
    r = b.handle("그만")
    assert r.end and not r.say


def test_idle_tells_app_to_stop_listening(hubmod):
    async def go():
        h, calls = make(hubmod)
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "오케이"}))
            idle = (await _until(ws, "idle"))[-1]
            assert idle["end"] is True and not calls["ai"]
            await ws.send_str(json.dumps({"t": "say", "text": "잠깐만"}))
            idle = (await _until(ws, "idle"))[-1]
            assert idle["wait"] is True and idle["end"] is False
        finally:
            await c.close()
    run(go())


def test_shaky_words_from_deepgram_confidence(hubmod):
    """Deepgram 낱말 확신도가 낮은 것만 '흔들린 낱말'로 (한 글자 토씨는 뺌)."""
    import services
    alt = {"transcript": "부거 영상 틀어 줘", "words": [
        {"word": "부거", "punctuated_word": "부거", "confidence": 0.31},
        {"word": "영상", "confidence": 0.97}, {"word": "틀어", "confidence": 0.92},
        {"word": "줘", "confidence": 0.2}]}
    assert services.unsure_words(alt) == ["부거"]
    assert services.unsure_words({"transcript": "x"}) == []


def test_shaky_memo_and_time_are_checked_first(hubmod):
    """잘 안 들린 낱말이 메모 내용이나 알림 시간에 있으면 바로 적지 않고 한 번 확인."""
    import server_brain
    import convo_memory
    b = server_brain.Brain(lambda s, m: "네.")
    r = b.handle("부거 맛집 메모해 줘", unsure=["부거"])
    assert r.pending and "적을까요" in r.say[0] and not convo_memory.memo_lines(3)
    r = b.handle("응")
    assert "메모했어요" in r.say[0] and any("부거" in x for x in convo_memory.memo_lines(3))
    r = b.handle("햄버거 메모해 줘", unsure=["햄버거"])
    r = b.handle("아니")
    assert r.pending and "다시" in r.say[0]
    assert not any("햄버거" in x for x in convo_memory.memo_lines(5))

    rem = []

    class R:
        def add(self, due, label, kind):
            rem.append((due, label))

        def upcoming(self):
            return []
    b = server_brain.Brain(lambda s, m: "네.", R())
    r = b.handle("3시에 회의 알려 줘", unsure=["3시에"])
    assert "맞아요" in r.say[0] and not rem
    r = b.handle("어 맞아")
    assert rem and rem[0][0].hour == 15
    r = b.handle("5시에 약속 알려 줘", unsure=["5시에"])
    r = b.handle("아니")
    assert "몇 시" in r.say[0] and len(rem) == 1
    r = b.handle("6시")
    assert len(rem) == 2 and rem[1][0].hour == 18
    # 확실히 들린 건 묻지 않고 바로
    b.handle("4시에 운동 알려 줘", unsure=["운동"])
    assert len(rem) == 3


def test_shaky_words_reach_ai_and_screen(hubmod):
    """대화에서는 흔들린 낱말을 AI 에게 알려 짐작 대신 되묻게 하고, 화면에도 표시."""
    import server_brain
    seen = []
    b = server_brain.Brain(lambda system, msgs: (seen.append(system), "혹시 버거 말씀이세요?")[1])
    b.handle("부거 어때", unsure=["부거"])
    assert "확실하지 않은 낱말: 부거" in seen[-1] and "되묻" in seen[-1]
    b.handle("오늘 기분 좋다")
    assert "확실하지 않은" not in seen[-1]

    class FakeLive:
        unsure = ["부거", "딴말"]

        def __init__(self, *a):
            pass

        async def start(self):
            pass

        async def feed(self, chunk):
            pass

        async def finish(self):
            return "부거 어때"

        async def close(self):
            pass

    async def go():
        h, _ = make(hubmod)
        h.live = FakeLive
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "audio_start", "mime": "audio/webm"}))
            await ws.send_bytes(b"a" * 900)
            await ws.send_str(json.dumps({"t": "audio_end"}))
            got = await _until(ws, "idle")
            heard = [m for m in got if m["t"] == "heard"]
            assert heard[0]["unsure"] == ["부거"]
        finally:
            await c.close()
    run(go())


def test_bare_small_hours_mean_afternoon():
    """'3시에 회의'처럼 오전·오후 없이 1~6시면 오후 (새벽은 '새벽 3시'라고 말함)."""
    from datetime import datetime
    from korean_time import parse_reminder
    eve = datetime(2026, 12, 16, 17, 40)
    morn = datetime(2026, 12, 16, 9, 0)
    assert parse_reminder("3시에 회의 알려 줘", eve).due == datetime(2026, 12, 17, 15, 0)
    assert parse_reminder("3시에 회의 알려 줘", morn).due == datetime(2026, 12, 16, 15, 0)
    assert parse_reminder("새벽 3시에 깨워 줘", eve).due == datetime(2026, 12, 17, 3, 0)
    assert parse_reminder("6시 반에 알려 줘", eve).due == datetime(2026, 12, 16, 18, 30)
    assert parse_reminder("9시에 알려 줘", eve).due == datetime(2026, 12, 16, 21, 0)
    assert parse_reminder("내일 2시에 알려 줘", eve).due == datetime(2026, 12, 17, 14, 0)
    assert parse_reminder("7시에 알려 줘", morn).due == datetime(2026, 12, 16, 19, 0)


def test_stop_mid_answer_frees_server_right_away(hubmod):
    """대답 중에 '그만'(끼어들기·누르기)하면 남은 대답 만들기를 바로 멈추고, 다음 말을 기다리지 않고 받음."""
    import threading
    first_said, pulled = threading.Event(), []

    def stream(system, msgs):
        if "두 번째" in msgs[-1]["content"]:
            yield "네, 두 번째 대답이에요."
            return
        yield "첫 문장은 이거예요. "
        for i in range(200):           # 끊지 않으면 한참 더 나옴
            first_said.wait(5)
            pulled.append(i)
            yield f"{i}번째 군말이 계속돼요. "
            import time as _t
            _t.sleep(0.01)

    async def go():
        h, _ = make(hubmod)
        h.brain.ask_stream = stream
        h.brain.ask_ai = lambda s, m: "안 씀"
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "첫 번째 질문"}))
            await _until(ws, "reply")
            first_said.set()
            await asyncio.sleep(0.05)
            await ws.send_str(json.dumps({"t": "stop"}))
            got = await _until(ws, "stopped", limit=400)
            await ws.send_str(json.dumps({"t": "say", "text": "두 번째 질문"}))
            t0 = time.monotonic()
            got = await _until(ws, "idle", limit=400)
            assert time.monotonic() - t0 < 2
            texts = replies(got)
            assert texts[-1] == "네, 두 번째 대답이에요."
            assert len(pulled) < 100                       # 첫 대답은 끝까지 안 만들고 멈춤
            assert sum(1 for m in got if m["t"] == "idle") == 1   # 끊긴 대답은 끝 신호도 안 보냄
        finally:
            await c.close()
    run(go())


def test_new_speech_cuts_old_answer(hubmod):
    """대답 중에 말을 시작(audio_start)하면 하던 대답은 끊김."""
    import threading
    go_on = threading.Event()

    def stream(system, msgs):
        yield "첫 문장이에요. "
        go_on.wait(5)
        yield "이건 안 나가야 해요."

    async def go():
        h, _ = make(hubmod)
        h.brain.ask_stream = stream
        h.live = None
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "아무 얘기나 해 줘"}))
            await _until(ws, "reply")
            await ws.send_str(json.dumps({"t": "audio_start", "mime": "audio/webm"}))
            await asyncio.sleep(0.05)
            go_on.set()
            await ws.send_bytes("메모 뭐 있어".encode() + b"\x00" * 900)
            await ws.send_str(json.dumps({"t": "audio_end"}))
            got = await _until(ws, "idle")
            assert "이건 안 나가야 해요." not in replies(got)
            assert [m["text"] for m in got if m["t"] == "heard"] == ["메모 뭐 있어"]
        finally:
            await c.close()
    run(go())


def test_check_endpoint_reports_without_keys(hubmod, monkeypatch):
    """연결 점검: 토큰이 있어야 되고, 키 값은 절대 돌려주지 않고, 잘됨/안됨만."""
    import services
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-secret-value")

    async def fake_key_check(name, session):
        return {"name": services.CHECK_NAMES[name], "ok": name == "DEEPGRAM_API_KEY",
                "note": "연결돼요" if services.key(name) else "키가 아직 없어요"}
    monkeypatch.setattr(services, "_check_key", fake_key_check)

    async def go():
        h, _ = make(hubmod)
        c = await _client(h, hubmod)
        try:
            r = await c.post("/api/check")
            assert r.status == 401
            r = await c.post("/api/check", headers={"Authorization": "Bearer " + TOKEN})
            body = await r.text()
            assert "dg-secret-value" not in body
            items = {i["name"]: i for i in json.loads(body)["items"]}
            assert items["받아쓰기 (Deepgram)"]["ok"] and items["대답 AI (Claude)"]["note"] == "키가 아직 없어요"
            assert items["목소리 (프라이데이)"]["ok"] and not items["집 PC"]["ok"]
            assert "서버 시계" in items
        finally:
            await c.close()
    run(go())


def test_check_key_reads_status_only(hubmod, monkeypatch):
    """키 점검은 돈 안 드는 목록 요청으로, 401 이면 '키가 맞지 않아요'."""
    import services
    from aiohttp import web as aweb
    monkeypatch.setenv("DEEPGRAM_API_KEY", "k1")
    seen = []

    async def projects(request):
        seen.append(request.headers.get("Authorization"))
        return aweb.json_response({}, status=401)

    async def go():
        app = aweb.Application()
        app.router.add_get("/v1/projects", projects)
        srv = TestServer(app)
        await srv.start_server()
        monkeypatch.setitem(services.CHECK_URLS, "DEEPGRAM_API_KEY",
                            (str(srv.make_url("/v1/projects")), lambda k: {"Authorization": f"Token {k}"}))
        import aiohttp
        async with aiohttp.ClientSession() as s:
            item = await services._check_key("DEEPGRAM_API_KEY", s)
        await srv.close()
        assert seen == ["Token k1"] and not item["ok"] and "맞지 않아요" in item["note"]
        assert "k1" not in json.dumps(item)
    run(go())


def test_vm_deploy_files_point_at_server_port():
    """내 서버(VM)용: Caddy 가 https 를 맡고 클로드 서버 포트로 넘김. 비밀 값은 파일에 없음."""
    import yaml
    comp = yaml.safe_load((SERVER / "vm" / "docker-compose.yml").read_text(encoding="utf-8"))
    assert comp["services"]["claude"]["build"]["dockerfile"] == "server/Dockerfile"
    assert "443:443" in comp["services"]["caddy"]["ports"]
    caddy = (SERVER / "vm" / "Caddyfile").read_text(encoding="utf-8")
    assert "reverse_proxy claude:8787" in caddy and "{$SITE}" in caddy
    assert "8787" in (SERVER / "Dockerfile").read_text(encoding="utf-8")
    for f in ("docker-compose.yml", "Caddyfile"):
        low = (SERVER / "vm" / f).read_text(encoding="utf-8").lower()
        assert "api_key" not in low and "token=" not in low


def test_said_fix_redoes_last_request_and_learns_word(hubmod):
    """'아니 부거 말고 버거' / '아니 버거라고' — 앞 말을 고쳐서 다시 하고, 고친 낱말은 받아쓰기 힌트로만 기억."""
    import server_brain
    calls = []
    b = server_brain.Brain(lambda s, m: (calls.append(m[-1]["content"]), "근처에 몇 군데 있어요.")[1])
    b.handle("부거 맛집 어디가 좋아")
    r = b.handle("아니 부거 말고 버거")
    assert calls[-1].startswith("버거 맛집 어디가 좋아"), calls
    assert r.say[0] == "아, 버거 말씀이셨군요."
    assert "버거" in b.stt_terms()
    # 다시 만든 Brain 도 기억함 (서버를 껐다 켜도)
    assert "버거" in server_brain.Brain(lambda s, m: "").heard_terms
    b.handle("아이유 노래 추천해 줘")
    b.handle("아니 아이브라고")
    assert calls[-1].startswith("아이브 노래 추천해 줘"), calls


def test_change_of_mind_is_not_a_fix(hubmod):
    """소리가 다른 말로 바꾸는 건 받아쓰기 고침이 아님 ('짜장 말고 짬뽕', '노래 틀어 달라고')."""
    import server_brain
    calls = []
    b = server_brain.Brain(lambda s, m: (calls.append(m[-1]["content"]), "네.")[1])
    b.handle("짜장 맛있는 데 알려 줘")
    b.handle("아니 짜장 말고 짬뽕")
    assert calls[-1].startswith("아니 짜장 말고 짬뽕")
    b.handle("노래 틀어 줘")
    r = b.handle("아니 노래 틀어 달라고")
    assert not any("말씀이셨군요" in x for x in r.say + r.streamed)


def test_question_reply_keeps_listening_longer(hubmod):
    """비서가 되물으면 (대답이 '?'로 끝나면) 앱이 다시 듣고, 대답할 시간을 더 줌 (티키타카)."""
    async def go():
        h, _ = make(hubmod, ai=lambda m: "좋네요. 어디로 가세요?")
        c = await _client(h, hubmod)
        try:
            ws = await _join(c)
            await _until(ws, "welcome")
            await ws.send_str(json.dumps({"t": "say", "text": "나 내일 여행 가"}))
            idle = [m for m in await _until(ws, "idle") if m["t"] == "idle"][-1]
            assert idle["listen_again"] and idle["asked"]
        finally:
            await c.close()
    run(go())


def test_memo_delete_last_and_ask_which(hubmod):
    """'방금 메모 지워'는 마지막 메모를, '메모 지워 줘'는 어떤 걸 지울지 물어봄 (예전엔 '방금'이 든 메모를 찾았음)."""
    import convo_memory
    import server_brain
    b = server_brain.Brain(lambda s, m: "네.")
    convo_memory.memo_forget(None, everything=True)
    b.handle("우유 사기 메모해 줘")
    b.handle("세탁소 들르기 메모해 줘")
    r = b.handle("방금 메모 지워")
    assert "세탁소" in r.say[0]
    r = b.handle("메모 지워 줘")
    assert r.say[0].startswith("어떤 메모를")
    r = b.handle("우유")
    assert "우유" in r.say[0] and "잊었어요" in r.say[0]
    assert convo_memory.memo_forget(None, everything=True) == []


def test_talk_style_on_server_changes_prompt_and_voice(hubmod):
    """'짧게 말해 줘'·'천천히 말해 줘'는 서버에서도 기억해서 AI 지시와 목소리 빠르기에 씀."""
    import server_brain
    import talk_style
    talk_style.save_json(talk_style.FILE, {})
    seen = []
    b = server_brain.Brain(lambda s, m: seen.append(s) or "네.")
    assert b.handle("좀 더 짧게 말해 줘").say == ["앞으로 짧게 말할게요."]
    b.handle("요즘 뭐 재밌는 거 있어?")
    assert "한 문장, 길어도 두 문장" in seen[-1] and "지훈님이 더 짧게" in seen[-1]
    assert b.handle("천천히 말해 줘").say == ["조금 더 천천히 말할게요."] and talk_style.rate("+12%") == "+2%"
    talk_style.save_json(talk_style.FILE, {})


def test_upload_transcribe_reports_unsure_words(hubmod):
    """녹음 올리기 경로도 확신 낮은 낱말을 돌려줌 (실시간 받아쓰기와 같게)."""
    import asyncio as _a
    import services

    class Resp:
        status = 200

        async def json(self):
            return {"results": {"channels": [{"alternatives": [{"transcript": "우유 사기 메모해 줘", "words": [
                {"word": "우유", "confidence": 0.3}, {"word": "사기", "confidence": 0.95}, {"word": "줘", "confidence": 0.2}]}]}]}}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Sess:
        def post(self, *a, **k):
            return Resp()
    old = services.key
    services.key = lambda n: "x"
    try:
        out = {}
        text = _a.run(services.transcribe(b"a", "audio/webm", Sess(), [], out=out))
    finally:
        services.key = old
    assert text == "우유 사기 메모해 줘" and out["unsure"] == ["우유"]
