"""집 PC 를 클로드 서버에 '손님'으로 붙입니다.

서버(휴대폰·웹)가 PC 조작을 부탁하면 여기서 받아 평소처럼 처리하고, 할 말은 PC 스피커 대신 서버로 돌려보냅니다.
설정의 server_url(https://...)이 있을 때만 켜지고, 접속 열쇠는 이 PC 의 .env 에 CLAUDE_SERVER_TOKEN 으로 둡니다
(지훈님이 설정 창에 직접 붙여 넣음. 값은 로그에 적지 않음).
연결 문제는 비서의 평소 동작에 영향을 주지 않습니다(끊기면 조금씩 기다렸다 다시 붙음)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import socket
import threading

log = logging.getLogger("server_link")
RUN_LIMIT = 22.0
ASK_LIMIT = 8.0
# 어디서든 같아야 하는 일: 메모와 알림은 서버 기억으로 (휴대폰에서 한 메모가 PC 에서도 보이게)
SHARED_KINDS = {"memo_add", "memo_read", "reminder", "reminder_ask", "reminder_list", "reminder_cancel"}


def ws_url(server_url: str) -> str:
    u = (server_url or "").strip().rstrip("/")
    if u.startswith("https://"):
        return "wss://" + u[8:] + "/ws"
    if u.startswith("http://"):
        return "ws://" + u[7:] + "/ws"
    if u.startswith(("ws://", "wss://")):
        return u if u.endswith("/ws") else u + "/ws"
    return ""


def http_url(server_url: str) -> str:
    """https 주소만 (열쇠를 실어 보내니까). 시험용으로 이 PC 안(localhost)은 http 도 됨."""
    u = (server_url or "").strip().rstrip("/")
    if u.startswith("wss://"):
        u = "https://" + u[6:]
    u = re.sub(r"/ws$", "", u)
    if u.startswith("https://") or re.match(r"http://(localhost|127\.0\.0\.1)(:\d+)?$", u):
        return u
    return ""


def pair_code(server_url: str, tok: str, timeout: float = 8) -> tuple[str, int] | None:
    """휴대폰을 붙일 6자리 번호 (서버가 5분 동안 한 번만 받아 줌). 안 되면 None. 열쇠 값은 기록하지 않음."""
    import urllib.request
    base = http_url(server_url)
    if not base or not tok:
        return None
    req = urllib.request.Request(base + "/api/pair/new", data=b"", method="POST",
                                 headers={"Authorization": "Bearer " + tok})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        code = str(d.get("code", ""))
        return (code, int(d.get("sec", 300))) if re.fullmatch(r"\d{6}", code) else None
    except Exception as e:  # noqa: BLE001
        log.info("연결 번호 받기 실패: %s", type(e).__name__)
        return None


def token() -> str:
    try:
        import fallback_ai
        return fallback_ai.api_key("CLAUDE_SERVER_TOKEN")
    except Exception:  # noqa: BLE001
        return os.environ.get("CLAUDE_SERVER_TOKEN", "").strip()


_WHERE_RE = re.compile(r"^\s*(?:(?:우리\s*)?집\s*에?\s*있는\s*|집\s*)?(?:pc|피씨|피시|컴퓨터|컴|데스크탑|데스크톱)\s*(?:에서|으로|로|에)\s+(?:좀\s+)?",
                       re.IGNORECASE)


def strip_where(text: str) -> str:
    """휴대폰에서 'PC에서 유튜브 켜 줘'처럼 말하면, PC 는 'PC에서' 를 빼고 들어야 이름을 제대로 찾음."""
    t = _WHERE_RE.sub("", text or "", count=1).strip()
    return t or (text or "").strip()


def run_remote(bot, text: str, lock: threading.Lock) -> list[str]:
    """비서에게 글로 시키고, 말하려던 내용을 모아 돌려줌."""
    text = strip_where(text)
    said: list[str] = []
    with lock:
        bot._remote = said
        try:
            bot.handle_text(text, False)
        except Exception:  # noqa: BLE001
            log.exception("원격 부탁 처리 실패")
            said.append("PC에서 처리하다가 문제가 생겼어요.")
        finally:
            bot._remote = None
    return said[:6]


POWER_SAY = {
    "shutdown": ("30초 뒤에 컴퓨터를 꺼요. 멈추려면 '끄기 취소'를 눌러 주세요.",
                 "휴대폰에서 끄라고 하셔서 30초 뒤에 컴퓨터를 꺼요. '종료 취소'라고 하시면 멈춰요."),
    "restart": ("30초 뒤에 다시 시작해요. 멈추려면 '끄기 취소'를 눌러 주세요.",
                "휴대폰에서 재시작하라고 하셔서 30초 뒤에 다시 시작해요. '종료 취소'라고 하시면 멈춰요."),
    "sleep": ("5초 뒤에 절전 모드로 들어가요.", "휴대폰에서 절전하라고 하셔서 곧 절전 모드로 들어가요."),
    "lock": ("화면을 잠갔어요.", ""),
    "cancel": ("끄기를 취소했어요.", "휴대폰에서 끄기를 취소했어요."),
}
POWER_DELAY = {"shutdown": 30, "restart": 30, "sleep": 5}


def do_power(bot, action: str, lock: threading.Lock | None = None) -> tuple[bool, str]:
    """휴대폰 '전원' 화면에서 온 명령 (서버가 휴대폰에서 한 번 더 확인받은 뒤에 보냄).
    끄기·재시작은 30초 여유를 두고 PC 에서도 소리로 알려서, 앞에 있는 사람이 멈출 수 있게."""
    import actions
    if action not in POWER_SAY:
        return False, "모르는 명령이에요."
    try:
        actions.power(action, POWER_DELAY.get(action, 0))
    except Exception:  # noqa: BLE001
        log.exception("전원 명령 실패")
        return False, "PC에서 실행하지 못했어요."
    phone, local = POWER_SAY[action]
    if local and bot is not None:
        def speak():                      # PC 에서도 소리로 (휴대폰 대답은 기다리지 않게 따로)
            got = lock.acquire(timeout=5) if lock is not None else True
            try:
                bot._say(local)
            except Exception:  # noqa: BLE001
                log.info("전원 알림 말하기 실패")
            finally:
                if lock is not None and got:
                    lock.release()
        threading.Thread(target=speak, daemon=True, name="power-say").start()
    log.info("휴대폰 전원 명령 실행: %s", action)
    return True, phone


class Link:
    def __init__(self, bot, server_url: str):
        self.bot = bot
        self.url = ws_url(server_url)
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self.online = False
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws = None
        self._asks: dict[str, asyncio.Future] = {}
        self.server_pending = False     # 서버가 되물은 게 있으면 다음 말도 서버로
        self._health: dict | None = None

    def ask(self, text: str) -> list[str] | None:
        """서버 기억으로 처리하고 할 말을 받음 (비서 스레드에서 부름). 연결이 없거나 늦으면 None → PC 가 직접."""
        loop, ws = self._loop, self._ws
        if not self.online or loop is None or ws is None or loop.is_closed():
            return None
        import uuid
        rid = uuid.uuid4().hex[:8]

        async def go():
            fut = loop.create_future()
            self._asks[rid] = fut
            try:
                await ws.send_str(json.dumps({"t": "ask", "id": rid, "text": text}, ensure_ascii=False))
                return await asyncio.wait_for(fut, ASK_LIMIT)
            finally:
                self._asks.pop(rid, None)
        try:
            m = asyncio.run_coroutine_threadsafe(go(), loop).result(ASK_LIMIT + 1)
        except Exception as e:  # noqa: BLE001
            log.info("서버에 묻기 실패, PC 가 직접: %s", type(e).__name__)
            return None
        self.server_pending = bool(m.get("pending"))
        return [str(x) for x in (m.get("say") or [])][:6]

    def send_health(self, h: dict) -> None:
        """스스로 점검 결과(버전·통과 여부·짧은 오류)를 서버에 (붙으면 다시 보냄)."""
        self._health = h
        loop, ws = self._loop, self._ws
        if not self.online or loop is None or ws is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(ws.send_str(json.dumps({"t": "health", "h": h}, ensure_ascii=False)), loop)
        except RuntimeError:
            pass

    def share_turn(self, who: str, text: str) -> None:
        """PC 에서 나눈 한 마디를 서버 대화 기록에 (기다리지 않음)."""
        loop, ws = self._loop, self._ws
        if not self.online or loop is None or ws is None or loop.is_closed() or not text:
            return
        msg = json.dumps({"t": "turn", "who": "user" if who == "user" else "me", "text": text[:200]},
                         ensure_ascii=False)
        try:
            asyncio.run_coroutine_threadsafe(ws.send_str(msg), loop)
        except RuntimeError:
            pass

    def _took_turns(self, items: list) -> None:
        """휴대폰에서 나눈 말을 PC 기억에도 (다시 서버로 보내지 않음)."""
        import convo_memory
        settings = getattr(self.bot, "settings", None)
        turns = getattr(self.bot, "_turns", None)
        for it in items[:4]:
            who = "user" if it.get("who") == "user" else "me"
            text = str(it.get("text", "")).strip()[:200]
            if not text:
                continue
            convo_memory.add(who, text, settings)
            if turns is not None:
                turns.append((who, text))
                del turns[:-8]

    def start(self) -> bool:
        if not self.url or not token():
            log.info("서버 연결 안 함 (주소나 열쇠 없음)")
            return False
        self._thread = threading.Thread(target=lambda: asyncio.run(self._main()), daemon=True, name="server-link")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        loop, ws = self._loop, self._ws
        if loop and ws is not None and not loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(ws.close(), loop)
            except RuntimeError:
                pass

    async def _main(self) -> None:
        import aiohttp
        self._loop = asyncio.get_running_loop()
        wait = 2.0
        async with aiohttp.ClientSession() as http:
            while not self._stop.is_set():
                try:
                    async with http.ws_connect(self.url, heartbeat=25, timeout=aiohttp.ClientWSTimeout(ws_close=10)) as ws:
                        self._ws = ws
                        await ws.send_str(json.dumps({"t": "hello", "token": token(), "role": "pc",
                                                      "name": socket.gethostname()[:40]}))
                        async for msg in ws:
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                continue
                            m = json.loads(msg.data)
                            if m.get("t") == "denied":
                                log.warning("서버가 열쇠를 받지 않았어요. 설정에서 열쇠를 확인해 주세요.")
                                self._stop.wait(300)
                                break
                            if m.get("t") == "welcome":
                                self.online, wait = True, 2.0
                                log.info("서버에 붙었어요")
                                await self._send_terms(ws)
                                if self._health:
                                    await ws.send_str(json.dumps({"t": "health", "h": self._health}, ensure_ascii=False))
                            elif m.get("t") == "run":
                                asyncio.create_task(self._run(ws, m))
                            elif m.get("t") == "power":
                                asyncio.create_task(self._power(ws, m))
                            elif m.get("t") == "turns":
                                self._took_turns(m.get("items") or [])
                            elif m.get("t") == "answer":
                                fut = self._asks.get(str(m.get("id")))
                                if fut and not fut.done():
                                    fut.set_result(m)
                            elif m.get("t") == "notify" and m.get("label"):
                                # 서버에 맞춘 알림 (휴대폰에서 맞춘 것도): PC 의 평소 알림처럼 (게임 중 규칙 그대로)
                                item = {"kind": "timer" if m.get("kind") == "timer" else "reminder",
                                        "label": str(m.get("label"))[:80]}
                                threading.Thread(target=self.bot._on_reminder, args=(item,), daemon=True).start()
                            if self._stop.is_set():
                                break
                except Exception as e:  # noqa: BLE001
                    log.info("서버 연결 끊김: %s", type(e).__name__)
                self._ws = None
                self.online = False
                if self._stop.wait(wait):
                    break
                wait = min(wait * 2, 60.0)

    async def _send_terms(self, ws) -> None:
        """이 PC 에서 자주 부르는 이름(앱·게임·영상 검색어, 고쳐서 배운 말)을 서버 받아쓰기 힌트로 알려 줌."""
        try:
            words = list(self.bot._stt_terms())[:50]
        except Exception:  # noqa: BLE001
            return
        await ws.send_str(json.dumps({"t": "terms", "words": words}, ensure_ascii=False))

    async def _power(self, ws, m: dict) -> None:
        act = str(m.get("action", ""))
        loop = asyncio.get_running_loop()
        ok, say = await loop.run_in_executor(None, do_power, self.bot, act, self.lock)
        await ws.send_str(json.dumps({"t": "power_done", "id": m.get("id"), "ok": ok, "say": say}, ensure_ascii=False))

    async def _run(self, ws, m: dict) -> None:
        text = str(m.get("text", ""))[:500]
        loop = asyncio.get_running_loop()
        try:
            said = await asyncio.wait_for(loop.run_in_executor(None, run_remote, self.bot, text, self.lock), RUN_LIMIT)
        except asyncio.TimeoutError:
            said = ["PC에서 아직 하고 있어요."]
        await ws.send_str(json.dumps({"t": "done", "id": m.get("id"), "said": said}, ensure_ascii=False))
