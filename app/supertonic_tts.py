"""Supertonic 3: PC 안에서 도는 한국어 목소리 10개 (인터넷 없이, 지훈님이 설치하기로 함).

받는 곳 (공식 배포처만):
- 프로그램: PyPI 의 supertonic==1.3.1 (만든 곳 Supertone, MIT 라이선스)
  같이 받는 것: onnxruntime(모델 실행), numpy, soundfile, huggingface-hub(모델 받기)
- 모델(약 400MB): Hugging Face 의 Supertone/supertonic-3 저장소.
  패키지 안에 정해진 버전(커밋)이 박혀 있어서 그 버전만 받습니다. 다른 저장소로 바꾸는
  환경 변수(SUPERTONIC_MODEL_REPO/REVISION)는 읽기 전에 지워서 남의 모델을 받지 않게 합니다.
- 저장 위치: %LOCALAPPDATA%\\ClaudeVoice\\models\\supertonic3 (로밍 폴더가 아니라 이 PC 에만)

글자는 이 PC 안에서만 소리로 바뀌고 어디로도 보내지 않습니다.
받기에 실패하거나 아직 다 안 받았으면 원래 목소리(선희 등)로 말합니다.
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import sys
import threading
import time
import wave
from pathlib import Path

log = logging.getLogger("supertonic")

PKGS = ["supertonic==1.3.1"]
MODEL = "supertonic-3"
PREFIX = "supertonic:"
VOICES = ["F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5"]
STEPS = 6                    # 품질 5(빠름)~12(좋음). 대답이 빨리 시작되게 기본 8보다 조금 낮춤
_engine = None
_styles: dict = {}
_engine_lock = threading.Lock()
_job_lock = threading.Lock()


def is_voice(v: str | None) -> bool:
    return bool(v) and str(v).startswith(PREFIX) and str(v)[len(PREFIX):] in VOICES


def voice_name(v: str) -> str:
    return str(v)[len(PREFIX):]


def model_dir() -> Path:
    from config import models_dir
    return models_dir() / "supertonic3"


def speed_for(rate: str) -> float:
    """edge 식 빠르기('+10%') -> Supertonic 빠르기(0.7~2.0)."""
    import voices
    return round(max(0.7, min(2.0, 1.0 + voices.parse_rate(rate) / 100.0)), 2)


def _clean_env() -> None:
    for k in ("SUPERTONIC_MODEL_REPO", "SUPERTONIC_MODEL_REVISION", "SUPERTONIC_CACHE_DIR"):
        os.environ.pop(k, None)


def available() -> bool:
    try:
        importlib.invalidate_caches()
        importlib.import_module("supertonic")
        return True
    except Exception:  # noqa: BLE001
        return False


def model_ready() -> bool:
    """모델 파일까지 다 받아 두었는지 (가볍게 파일만 봄)."""
    d = model_dir()
    try:
        return (d / "ready.json").exists() and any(d.rglob("*.onnx"))
    except OSError:
        return False


_ready_seen = False


def ready() -> bool:
    global _ready_seen
    if _ready_seen:
        return True
    _ready_seen = model_ready() and available()
    return _ready_seen


# ------------------------------------------------------------------ 자동 설치
def _marker() -> Path:
    from config import data_dir
    return data_dir() / "supertonic_install.json"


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


def install(timeout: float = 1200) -> tuple[bool, str]:
    import aec
    return aec.pip_install(PKGS, timeout=timeout, check=available)


def download_model() -> tuple[bool, str]:
    """공식 저장소에서 정해진 버전의 모델을 받고, 한 번 불러 봐서 되면 ready.json 을 남김."""
    try:
        eng = get_engine(auto_download=True)
        style = _style(eng, "F1")
        eng.synthesize("준비됐어요.", voice_style=style, total_steps=STEPS, lang="ko")
        d = model_dir()
        (d / "ready.json").write_text(json.dumps({"at": time.time(), "model": MODEL}), encoding="utf-8")
        return True, "준비됨"
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:300]


def ensure_ready(settings: dict, on_ready, *, force: bool = False) -> bool:
    """설치가 안 됐으면 뒤에서 조용히 프로그램과 모델을 받고, 다 되면 on_ready() 를 부름.
    바로 쓸 수 있으면 True. (윈도우에서만, 시험 중에는 하지 않음)"""
    if settings.get("supertonic", True) is False:
        return False
    if ready():
        return True
    if os.name != "nt" or os.environ.get("CLAUDE_VOICE_DRYRUN") or "pytest" in sys.modules:
        return False
    import aec
    if not force and not aec.may_try(marker=_read_marker()):
        log.info("Supertonic 받기는 최근에 실패해서 나중에 다시 해 볼게요")
        return False

    def run():
        if not _job_lock.acquire(blocking=False):
            return
        try:
            m = _read_marker()
            m.setdefault("tries", []).append(time.time())
            m["tries"] = m["tries"][-10:]
            _write_marker(m)
            ok, why = (True, "")
            if not available():
                log.info("Supertonic 프로그램 설치 시작: %s", " ".join(PKGS))
                ok, why = install()
            if ok:
                log.info("Supertonic 모델 받기 시작 (약 400MB, 한 번만)")
                ok, why = download_model()
            m["last"] = {"ok": ok, "at": time.time(), "why": why if not ok else ""}
            if ok:
                m["tries"] = []
            _write_marker(m)
            if ok:
                log.info("Supertonic 목소리 준비 완료")
                try:
                    on_ready()
                except Exception:  # noqa: BLE001
                    log.exception("Supertonic 준비 알림 실패")
            else:
                log.warning("Supertonic 받기 실패 (지금 목소리로 계속 말해요): %s", why)
        finally:
            _job_lock.release()

    threading.Thread(target=run, daemon=True, name="supertonic-install").start()
    return False


def status_text(settings: dict) -> str:
    if settings.get("supertonic", True) is False:
        return "슈퍼토닉 목소리는 꺼져 있어요."
    if ready():
        return "슈퍼토닉 목소리 10개가 준비됐어요. 인터넷 없이 PC 안에서 말해요."
    last = _read_marker().get("last") or {}
    if last and not last.get("ok"):
        return "슈퍼토닉을 받지 못했어요. 지금은 원래 목소리로 말하고, 나중에 다시 받아 볼게요."
    return "슈퍼토닉 목소리(약 400MB)를 뒤에서 받는 중이에요. 다 되면 알아서 쓸 수 있어요."


# ------------------------------------------------------------------ 말 만들기
def get_engine(auto_download: bool = False):
    global _engine
    with _engine_lock:
        if _engine is None:
            _clean_env()
            from supertonic import TTS
            d = model_dir()
            d.mkdir(parents=True, exist_ok=True)
            # 게임 중에도 PC 가 버벅이지 않게 CPU 를 다 쓰지 않음 (최대 4개)
            threads = max(1, min(4, (os.cpu_count() or 4) // 2))
            _engine = TTS(model=MODEL, model_dir=d, auto_download=auto_download,
                          intra_op_num_threads=threads, inter_op_num_threads=1)
        return _engine


def _style(eng, name: str):
    key = (id(eng), name)
    if key not in _styles:
        _styles[key] = eng.get_voice_style(voice_name=name)
    return _styles[key]


def preload() -> None:
    """첫 대답이 늦지 않게 모델을 미리 불러 둠 (뒤에서)."""
    if not ready():
        return

    def run():
        try:
            eng = get_engine()
            # 첫 대답이 늦지 않게 짧은 말을 한 번 만들어 봄 (처음 한 번 느린 준비를 미리 끝냄)
            eng.synthesize("네.", voice_style=_style(eng, "F1"), total_steps=STEPS, lang="ko")
            log.info("Supertonic 미리 불러 둠")
        except Exception as e:  # noqa: BLE001
            log.warning("Supertonic 불러오기 실패: %s", e)
    threading.Thread(target=run, daemon=True, name="supertonic-preload").start()


def write_wav(path: Path, samples, rate: int) -> None:
    import numpy as np
    a = np.asarray(samples, dtype=np.float32).reshape(-1)
    pcm = (np.clip(a, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(pcm)


def synth(text: str, voice: str, rate: str, path: Path, engine=None) -> bool:
    """글자 -> wav 파일. 안 되면 False (그러면 원래 목소리로)."""
    if not text or not is_voice(voice):
        return False
    if engine is None and not ready():
        return False
    try:
        eng = engine or get_engine()
        wav, _dur = eng.synthesize(text, voice_style=_style(eng, voice_name(voice)), total_steps=STEPS,
                                   speed=speed_for(rate), silence_duration=0.15, lang="ko")
        write_wav(path, wav, eng.sample_rate)
        return path.exists() and path.stat().st_size > 44
    except Exception as e:  # noqa: BLE001
        log.warning("Supertonic 말 만들기 실패, 원래 목소리로: %s", e)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return False
