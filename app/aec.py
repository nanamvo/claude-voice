"""메아리 제거 (스피커에서 나온 소리를 마이크 소리에서 지움).

비서 목소리나 유튜브·게임 소리가 스피커에서 나오면 마이크에도 다시 들어가서,
헤드셋이 아니면 "그만" 한 마디로 멈추게 하기가 위험했어요(자기 목소리를 지훈님 말로 착각).
그래서 스피커로 나가는 소리를 그대로 받아(윈도우 '루프백' 녹음) 기준으로 삼고,
WebRTC 메아리 제거기(구글이 만들고 크롬·디스코드·줌 등이 쓰는 것)로 마이크 소리에서 빼요.

쓰는 패키지 (공식 저장소 PyPI, 널리 쓰임):
- livekit      : WebRTC 오디오 처리기(AudioProcessingModule)가 들어 있는 윈도우용 빌드
- soundcard    : 스피커로 나가는 소리를 녹음(루프백)하는 순수 파이썬 패키지

두 패키지가 없거나, 설치가 실패하거나, 처리 중 문제가 생기면 아무것도 하지 않고
원래 마이크 소리를 그대로 넘깁니다(지금처럼 헤드셋일 때만 '그만' 한 마디로 멈춤).
녹음은 어디에도 저장하거나 보내지 않습니다.
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

try:
    import numpy as np
except ImportError:  # 설정창만 열 때 등
    np = None

log = logging.getLogger("aec")
RATE = 16000
FRAME = 160                 # WebRTC 는 10ms 단위로 처리 (16kHz -> 160 샘플)
PKGS = ["livekit==1.3.0", "soundcard==0.4.6"]
RETRY_HOURS = 6             # 설치 실패하면 이만큼 지나서 다시
MAX_TRIES_WEEK = 3          # 일주일에 최대 몇 번 시도
_install_lock = threading.Lock()


def available() -> bool:
    try:
        importlib.invalidate_caches()
        importlib.import_module("livekit.rtc")
        importlib.import_module("soundcard")
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ 자동 설치
def _marker() -> Path:
    from config import data_dir
    return data_dir() / "aec_install.json"


def _read_marker() -> dict:
    try:
        return json.loads(_marker().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _write_marker(d: dict) -> None:
    try:
        _marker().write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def may_try(now: float | None = None, marker: dict | None = None) -> bool:
    """설치를 지금 시도해도 되는지 (실패가 반복되면 너무 자주 안 함)."""
    now = now or time.time()
    m = marker if marker is not None else _read_marker()
    tries = [t for t in m.get("tries", []) if now - t < 7 * 86400]
    if len(tries) >= MAX_TRIES_WEEK:
        return False
    if tries and now - max(tries) < RETRY_HOURS * 3600:
        return False
    return True


def _python_exe() -> str:
    exe = Path(sys.executable)
    if os.name == "nt" and exe.name.lower() == "pythonw.exe":
        cand = exe.with_name("python.exe")
        if cand.exists():
            return str(cand)
    return str(exe)


_pip_lock = threading.Lock()   # 패키지 설치는 한 번에 하나씩 (메아리 제거·Supertonic 이 겹치지 않게)


def pip_install(pkgs: list[str], timeout: float = 900, check=None) -> tuple[bool, str]:
    """공식 저장소(PyPI)에서 정해진 패키지만 설치. (성공 여부, 짧은 설명)"""
    cmd = [_python_exe(), "-m", "pip", "install", "--disable-pip-version-check", "-q", *pkgs]
    with _pip_lock:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                               creationflags=0x08000000 if os.name == "nt" else 0)
        except Exception as e:  # noqa: BLE001
            return False, str(e)[:300]
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "")[-300:]
    return (check() if check else True), "설치됨"


def install(timeout: float = 900) -> tuple[bool, str]:
    """메아리 제거 두 패키지 설치."""
    return pip_install(PKGS, timeout=timeout, check=available)


def ensure_installed(settings: dict, on_ready, *, force: bool = False) -> bool:
    """메아리 제거가 켜져 있는데 패키지가 없으면 뒤에서 조용히 설치하고, 되면 on_ready() 를 부름.
    바로 쓸 수 있으면 True. (윈도우에서만, 시험 중에는 하지 않음)"""
    if settings.get("echo_cancel", True) is False:
        return False
    if available():
        return True
    if os.name != "nt" or os.environ.get("CLAUDE_VOICE_DRYRUN") or "pytest" in sys.modules:
        return False
    if not force and not may_try():
        log.info("메아리 제거 설치는 최근에 실패해서 나중에 다시 해 볼게요")
        return False

    def run():
        if not _install_lock.acquire(blocking=False):
            return
        try:
            m = _read_marker()
            m.setdefault("tries", []).append(time.time())
            m["tries"] = m["tries"][-10:]
            _write_marker(m)
            log.info("메아리 제거 패키지 설치 시작: %s", " ".join(PKGS))
            ok, why = install()
            m["last"] = {"ok": ok, "at": time.time(), "why": why if not ok else ""}
            if ok:
                m["tries"] = []
            _write_marker(m)
            if ok:
                log.info("메아리 제거 패키지 설치 완료")
                try:
                    on_ready()
                except Exception:  # noqa: BLE001
                    log.exception("메아리 제거 켜기 실패")
            else:
                log.warning("메아리 제거 패키지 설치 실패 (헤드셋일 때만 '그만'으로 멈춰요): %s", why)
        finally:
            _install_lock.release()

    threading.Thread(target=run, daemon=True, name="aec-install").start()
    return False


def status_text(settings: dict) -> str:
    """설정창에 보여 줄 한 줄."""
    if settings.get("echo_cancel", True) is False:
        return "꺼져 있어요. 스피커로 들을 땐 \"클로드, 그만\"으로만 멈춰요."
    if available():
        return "준비됐어요. 스피커로 들을 때도 \"그만\" 한 마디로 멈출 수 있어요."
    last = _read_marker().get("last") or {}
    if last and not last.get("ok"):
        return "설치가 잘 안 돼서, 지금은 헤드셋일 때만 \"그만\" 한 마디로 멈춰요. 나중에 다시 설치해 볼게요."
    return "처음 한 번 필요한 부품을 뒤에서 받는 중이에요 (몇 분). 다 되면 알아서 켜져요."


# ------------------------------------------------------------------ 메아리 제거기
class EchoCanceller:
    """마이크 조각(16kHz 16bit mono bytes)을 넣으면 스피커 소리를 뺀 조각을 돌려줌."""

    REF_MAX = 40            # 기준 소리 최대 0.4초까지 쌓음 (넘으면 오래된 것부터 버림)

    def __init__(self, apm=None, start_loopback: bool = True):
        self.enabled = True
        self.error: str | None = None
        self._ref: deque[bytes] = deque(maxlen=self.REF_MAX)
        self._ref_lock = threading.Lock()
        self.last_ref = 0.0          # 기준 소리가 마지막으로 들어온 시각
        self.last_ref_sound = 0.0    # 기준 소리에 실제로 소리가 있었던 마지막 시각
        self._stop = threading.Event()
        self._zero = bytes(FRAME * 2)
        if apm is None:
            from livekit import rtc
            self._rtc = rtc
            apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=False,
                                            high_pass_filter=True, auto_gain_control=False)
        else:
            self._rtc = None
        self.apm = apm
        if start_loopback:
            threading.Thread(target=self._loopback, daemon=True, name="aec-loopback").start()

    # 스피커 소리 받기 --------------------------------------------------
    def push_reference(self, data: bytes) -> None:
        """스피커로 나간 소리(16kHz 16bit mono)를 10ms 단위로 쌓음."""
        now = time.time()
        with self._ref_lock:
            for i in range(0, len(data) - FRAME * 2 + 1, FRAME * 2):
                fr = data[i:i + FRAME * 2]
                self._ref.append(fr)
            self.last_ref = now
        if data and np.abs(np.frombuffer(data, dtype=np.int16)).max(initial=0) > 60:
            self.last_ref_sound = now

    def _loopback(self) -> None:
        if os.name == "nt":
            try:
                import ctypes
                ctypes.windll.ole32.CoInitializeEx(None, 0)
            except Exception:  # noqa: BLE001
                pass
        while not self._stop.is_set() and self.enabled:
            try:
                import soundcard as sc
                spk = sc.default_speaker()
                mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
                log.info("메아리 제거 기준 소리: %s", spk.name)
                with mic.recorder(samplerate=RATE, channels=1, blocksize=FRAME) as rec:
                    checked = time.time()
                    while not self._stop.is_set() and self.enabled:
                        data = rec.record(numframes=FRAME * 2)
                        a = np.asarray(data, dtype=np.float32)
                        if a.ndim > 1:
                            a = a.mean(axis=1)
                        pcm = (np.clip(a, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
                        self.push_reference(pcm)
                        if time.time() - checked > 3:   # 기본 스피커가 바뀌면 다시 엶
                            checked = time.time()
                            if str(sc.default_speaker().name) != str(spk.name):
                                break
            except Exception as e:  # noqa: BLE001
                self.error = str(e)[:200]
                log.warning("스피커 소리 받기 실패, 3초 뒤 다시: %s", e)
                time.sleep(3)

    def _next_ref(self) -> bytes:
        with self._ref_lock:
            # 너무 쌓이면(마이크보다 앞서가면) 지연이 커지니 앞부분을 버림
            while len(self._ref) > 25:
                self._ref.popleft()
            return self._ref.popleft() if self._ref else self._zero

    # 마이크 소리 처리 --------------------------------------------------
    def _frame(self, data: bytes):
        if self._rtc is not None:
            return self._rtc.AudioFrame(bytearray(data), RATE, 1, FRAME)
        return bytearray(data)

    @staticmethod
    def _bytes(frame) -> bytes:
        d = getattr(frame, "data", frame)
        try:
            return bytes(memoryview(d).cast("B"))
        except TypeError:
            return bytes(d)

    def process(self, block: bytes) -> bytes:
        if not self.enabled or not block:
            return block
        try:
            out = bytearray()
            n = len(block) - len(block) % (FRAME * 2)
            for i in range(0, n, FRAME * 2):
                ref = self._frame(self._next_ref())
                self.apm.process_reverse_stream(ref)
                mic = self._frame(block[i:i + FRAME * 2])
                self.apm.process_stream(mic)
                out += self._bytes(mic)
            out += block[n:]
            return bytes(out)
        except Exception as e:  # noqa: BLE001
            self.enabled = False
            self.error = str(e)[:200]
            log.warning("메아리 제거를 끕니다 (원래 마이크 소리로): %s", e)
            return block

    def cancelling(self, within: float = 1.5) -> bool:
        """지금 스피커 소리를 실제로 받아서 지우는 중인지 (끼어들기 '그만' 판단용)."""
        return self.enabled and (time.time() - self.last_ref_sound) < within

    def stop(self) -> None:
        self._stop.set()


def create() -> EchoCanceller | None:
    """패키지가 있으면 메아리 제거기를 만들고, 없거나 실패하면 None (원래대로)."""
    if not available():
        return None
    try:
        return EchoCanceller()
    except Exception as e:  # noqa: BLE001
        log.warning("메아리 제거를 켜지 못했어요 (원래대로 들어요): %s", e)
        return None
