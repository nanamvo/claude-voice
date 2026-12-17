"""Deepgram 받아쓰기 (인터넷, nova-3 한국어).

- 키는 %APPDATA%\\ClaudeVoice\\.env 의 DEEPGRAM_API_KEY 에만 있음 (설정 창에서 붙여 넣음). 로그에 절대 안 남김.
- 설치된 앱·게임 이름, 명령어, 고쳐 말해서 배운 말을 'keyterm' 힌트로 같이 보냄.
  (공식 문서: keyterm 을 낱말마다 반복해서 보내고, 전부 합쳐 500 토큰까지. nova-3 만 지원)
- 실패하면 None 을 돌려주고 잠시 쉼 -> 비서는 그동안 PC 안의 Whisper 로 받아씀.
  키가 틀림(401/403): 키를 바꿀 때까지 / 크레딧 소진(402): 30분 / 한도(429): 30초 / 인터넷·서버 문제: 20초부터 늘려 감.
"""
from __future__ import annotations

import http.client
import io
import json
import logging
import ssl
import threading
import time
import urllib.parse
import wave

log = logging.getLogger("deepgram")

HOST = "api.deepgram.com"
ENV = "DEEPGRAM_API_KEY"
KEY_PAGE = "https://console.deepgram.com/"
MAX_TERMS = 40
MAX_TERM_CHARS = 220      # 한국어는 글자당 토큰이 많을 수 있어서 500 토큰보다 넉넉히 아래로
RATE = 16000


def wav_bytes(audio: bytes, rate: int = RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(audio)
    return buf.getvalue()


def pick_terms(words: list[str]) -> list[str]:
    out, used = [], 0
    for w in words:
        w = " ".join((w or "").split())
        if not w or w in out or len(w) > 40:
            continue
        if len(out) >= MAX_TERMS or used + len(w) > MAX_TERM_CHARS:
            break
        out.append(w)
        used += len(w)
    return out


def listen_path(terms: list[str], language: str = "ko", model: str = "nova-3") -> str:
    q = [("model", model), ("language", language), ("smart_format", "true"), ("punctuate", "true")]
    q += [("keyterm", t) for t in terms]
    return "/v1/listen?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)


def transcript_of(data: dict) -> str:
    try:
        return (data["results"]["channels"][0]["alternatives"][0].get("transcript") or "").strip()
    except (KeyError, IndexError, TypeError):
        return ""


class DeepgramError(Exception):
    def __init__(self, status: int, msg: str = ""):
        super().__init__(f"{status} {msg}".strip())
        self.status = status


class DeepgramSTT:
    def __init__(self, key_getter, terms_getter=None, timeout: float = 3.0, on_switch=None,
                 language: str = "ko", model: str = "nova-3"):
        self._key_getter = key_getter
        self._terms_getter = terms_getter or (lambda: [])
        self.timeout = timeout
        self.on_switch = on_switch          # (이유) -> None : 키 문제·크레딧 소진을 한 번 알려 줌
        self.language, self.model = language, model
        self._conn: http.client.HTTPSConnection | None = None
        self._lock = threading.Lock()
        self._down_until = 0.0
        self._bad_key: str | None = None    # 틀린 키 (바뀌면 다시 시도)
        self._backoff = 20.0
        self._net_fails = 0                 # 연달아 난 연결 실패 수 (한 번 끊겼다고 몇 분씩 쉬지 않음)
        self._no_terms = False              # (예전 이름, 쓰지 않음)
        self._term_cap = MAX_TERMS          # 힌트 때문에 400 이 나면 반씩 줄여 봄 (예전엔 영영 힌트 없이 보냈음)
        self._told: set[str] = set()
        self.last_ms = 0
        self.last_error = ""
        self.last_words: list[tuple[str, float]] = []

    # ---------------------------------------------------------------- 상태
    def key(self) -> str:
        try:
            return (self._key_getter() or "").strip()
        except Exception:  # noqa: BLE001
            return ""

    def usable(self) -> bool:
        k = self.key()
        if not k or (self._bad_key and k == self._bad_key):
            return False
        return time.time() >= self._down_until

    def _rest(self, sec: float, reason: str) -> None:
        self._down_until = time.time() + sec
        self.last_error = reason
        log.warning("Deepgram 잠시 쉼 %.0f초: %s (그동안 PC 받아쓰기)", sec, reason)
        if reason in ("key", "credit") and reason not in self._told and self.on_switch:
            self._told.add(reason)
            try:
                self.on_switch(reason)
            except Exception:  # noqa: BLE001
                log.exception("알림 실패")

    # ---------------------------------------------------------------- 요청
    def _wait_for(self, audio_sec: float) -> float:
        """말이 길면 서버도 오래 걸림: 기다리는 시간을 말 길이에 맞춤 (짧으면 3초, 길어도 8초까지)."""
        return min(8.0, max(self.timeout, 2.0 + 0.25 * max(0.0, audio_sec)))

    def _request(self, method: str, path: str, body: bytes | None, key: str, ctype: str = "audio/wav",
                 wait: float | None = None):
        headers = {"Authorization": "Token " + key, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = ctype
        for attempt in (0, 1):
            if self._conn is None:
                self._conn = http.client.HTTPSConnection(HOST, timeout=self.timeout,
                                                         context=ssl.create_default_context())
            try:
                if wait:
                    self._conn.timeout = wait
                    if self._conn.sock is not None:
                        self._conn.sock.settimeout(wait)
                self._conn.request(method, path, body=body, headers=headers)
                r = self._conn.getresponse()
                return r.status, r.read()
            except (http.client.HTTPException, ConnectionError, ssl.SSLError) as e:
                self._close()
                if attempt:  # 오래 쉬던 연결이 끊긴 경우만 한 번 더
                    raise OSError(str(e)) from e
            except OSError:
                self._close()
                raise
        raise OSError("unreachable")

    def _close(self) -> None:
        try:
            if self._conn:
                self._conn.close()
        except Exception:  # noqa: BLE001
            pass
        self._conn = None

    def transcribe(self, audio: bytes) -> str | None:
        """받아쓴 글. 못 하면 None (호출한 쪽이 PC 받아쓰기로 넘어감)."""
        if not self.usable() or not audio or len(audio) < RATE * 2 * 0.3:
            return None
        self.last_words = []
        key = self.key()
        terms = pick_terms(list(self._terms_getter() or []))[:self._term_cap]
        body = wav_bytes(audio)
        wait = self._wait_for(len(audio) / (RATE * 2))
        t = time.time()
        try:
            with self._lock:
                status, raw = self._request("POST", listen_path(terms, self.language, self.model), body, key,
                                            wait=wait)
                if status == 400 and terms:
                    self._term_cap = len(terms) // 2
                    log.warning("Deepgram 400 - 힌트를 %d개로 줄이고 이번엔 힌트 없이 다시 보냄", self._term_cap)
                    status, raw = self._request("POST", listen_path([], self.language, self.model), body, key,
                                                wait=wait)
        except (OSError, TimeoutError) as e:
            # 한 번 늦거나 끊긴 걸로 몇 분씩 PC 받아쓰기(정확도 낮음)로 빠지지 않음:
            # 이번 말만 PC 로 받아쓰고, 3번 연달아 실패할 때만 잠깐 쉼
            self._net_fails += 1
            self.last_error = "network"
            if self._net_fails >= 3:
                self._rest(min(self._backoff, 120), "network")
                self._backoff = min(self._backoff * 2, 120)
            log.warning("Deepgram 연결 실패(%d번째, %.1f초 기다림): %s", self._net_fails, wait, type(e).__name__)
            return None
        self.last_ms = int((time.time() - t) * 1000)
        if status in (401, 403):
            self._bad_key = key
            self._rest(0, "key")
            return None
        if status == 402:
            self._rest(1800, "credit")
            return None
        if status == 429:
            self._rest(30, "limit")
            return None
        if status >= 400:
            self._rest(min(self._backoff, 300), f"http {status}")
            self._backoff = min(self._backoff * 2, 300)
            return None
        self._backoff, self.last_error, self._net_fails = 20.0, "", 0
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            return None
        text = transcript_of(data)
        try:
            import low_conf
            self.last_words = low_conf.words_of(data)   # 낱말별 자신감 (자신감 낮은 이름은 되묻기용)
        except Exception:  # noqa: BLE001
            self.last_words = []
        log.info("Deepgram %dms", self.last_ms)
        return text or None


def check(key: str, timeout: float = 6.0) -> tuple[bool, str]:
    """설정 창 '연결 확인'. 키 값은 돌려주거나 적지 않음."""
    key = (key or "").strip()
    if not key:
        return False, "키를 먼저 붙여 넣어 주세요."
    dg = DeepgramSTT(lambda: key, timeout=timeout)
    try:
        status, _ = dg._request("GET", "/v1/projects", None, key)
        if status == 403:  # 프로젝트 보기 권한이 없는 키일 수 있음 -> 아주 짧은 무음으로 받아쓰기를 시험
            status, _ = dg._request("POST", listen_path([]), wav_bytes(b"\0\0" * int(RATE * 0.5)), key)
    except (OSError, TimeoutError):
        return False, "Deepgram 에 연결하지 못했어요. 인터넷 연결을 확인해 주세요."
    finally:
        dg._close()
    if status == 200:
        return True, "연결됐어요. 이제 Deepgram 으로 받아써요."
    if status in (401, 403):
        return False, "키가 맞지 않아요. Deepgram 에서 키를 다시 복사해 붙여 넣어 주세요."
    if status == 402:
        return False, "Deepgram 크레딧이 없어요. 그동안은 PC 받아쓰기를 써요."
    return False, f"Deepgram 이 오류({status})를 돌려줬어요. 잠시 뒤에 다시 눌러 주세요."
