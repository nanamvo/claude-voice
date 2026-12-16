"""업데이트 뒤(그리고 켤 때마다) 스스로 점검: 켜짐, 노치, 마이크, 받아쓰기 연결.

결과는 프로그램 폴더 바깥(시작기가 읽는 곳)의 health.json 과 health_log.txt 에 남깁니다.
대화·목소리·화면 내용은 적지 않고, 버전·통과 여부·짧은 오류 요약만 적습니다. 키 값도 적지 않습니다.
꼭 필요한 것(켜짐·노치·비서 일꾼)이 실패하면 시작기가 이전 버전으로 되돌립니다.
마이크·인터넷처럼 PC 상황 탓일 수 있는 것은 기록만 합니다."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

log = logging.getLogger("self_check")
BASE = Path(__file__).resolve().parent.parent.parent      # ...\ClaudeVoice (program 의 바깥)
HEALTH = BASE / "health.json"
HISTORY = BASE / "health_log.txt"


def _short(msg) -> str:
    return str(msg or "")[:120]


def notch_ok(overlay) -> bool:
    try:
        return bool(overlay.win.winfo_exists())
    except Exception:  # noqa: BLE001
        return False


def mic_state(bot) -> tuple[bool | None, str]:
    lis = getattr(bot, "listener", None)
    if lis is None:
        return None, "마이크를 쓰지 않는 상태"
    if getattr(lis, "error", None):
        return False, _short(lis.error)
    if not lis.is_alive():
        return False, "마이크 듣기가 멈춤"
    return True, ""


def stt_state(settings: dict) -> tuple[bool | None, str]:
    if not settings.get("deepgram", True):
        return None, "PC 받아쓰기 사용"
    try:
        import fallback_ai
        import stt_deepgram
        key = fallback_ai.api_key("DEEPGRAM_API_KEY")
        if not key:
            return None, "Deepgram 키 없음 (PC 받아쓰기 사용)"
        ok, msg = stt_deepgram.check(key, timeout=6.0)
        return ok, "" if ok else _short(msg)
    except Exception as e:  # noqa: BLE001
        return False, f"받아쓰기 점검 오류: {type(e).__name__}"


def worker_ok() -> bool:
    return any(t.name == "worker" and t.is_alive() for t in threading.enumerate())


def version() -> str:
    try:
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "?"


def build(notch: bool, mic: tuple, stt: tuple, worker: bool) -> dict:
    checks = {"start": True, "notch": notch, "worker": worker, "mic": mic[0], "stt": stt[0]}
    errors = [_short(m) for m in (mic[1] if mic[0] is False else "", stt[1] if stt[0] is False else "") if m]
    if not notch:
        errors.append("노치 창이 안 뜸")
    if not worker:
        errors.append("비서 일꾼이 멈춤")
    return {"version": version(), "at": time.time(), "pid": os.getpid(), "checks": checks,
            "critical_ok": bool(notch and worker), "all_ok": all(v is not False for v in checks.values()),
            "errors": errors[:5]}


def save(h: dict) -> None:
    try:
        tmp = HEALTH.with_suffix(".tmp")
        tmp.write_text(json.dumps(h, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, HEALTH)
        with open(HISTORY, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + f"{h['version']} "
                    + ("통과" if h["all_ok"] else ("부분 실패" if h["critical_ok"] else "실패"))
                    + (" - " + "; ".join(h["errors"]) if h["errors"] else "") + "\n")
        # 오래된 기록은 줄임 (200줄)
        lines = HISTORY.read_text(encoding="utf-8").splitlines()
        if len(lines) > 400:
            HISTORY.write_text("\n".join(lines[-200:]) + "\n", encoding="utf-8")
    except OSError as e:
        log.info("점검 결과를 못 적음: %s", type(e).__name__)


def start(root, overlay, bot, settings: dict, after_ms: int = 20000, on_done=None) -> None:
    """켜고 20초 뒤 점검 (노치는 화면 스레드에서, 인터넷 점검은 따로)."""
    def go():
        notch = notch_ok(overlay)

        def rest():
            h = build(notch, mic_state(bot), stt_state(settings), worker_ok())
            save(h)
            log.info("스스로 점검: %s", "통과" if h["all_ok"] else h["errors"])
            if on_done:
                try:
                    on_done(h)
                except Exception:  # noqa: BLE001
                    pass
        threading.Thread(target=rest, daemon=True, name="self-check").start()
    root.after(after_ms, go)
