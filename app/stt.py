"""정확한 받아쓰기 (faster-whisper, 내 컴퓨터에서 실행, 인터넷 불필요).

처음 한 번만 모델 파일을 받습니다 (small 기준 약 460MB).
"""
from __future__ import annotations

import logging
import os
import threading
import time

import numpy as np

from config import models_dir

log = logging.getLogger("stt")

# 조용할 때 Whisper 가 지어내는 대표적인 문장들
HALLUCINATIONS = ("시청해 주셔서 감사합니다", "구독과 좋아요", "감사합니다.", "MBC 뉴스", "자막 제공",
                  "다음 영상에서 만나요", "시청해주셔서 감사합니다", "구독 좋아요")

HINT = "클로드, 유튜브 켜줘, 일시정지, 다시 재생, 다음 영상, 게임 켜줘, 열어줘, 틀어줘, 저장해줘, 컴퓨터 꺼줘, 알림 맞춰줘, 볼륨 올려줘."
VOCAB_CHARS = 130      # 받아쓰기 힌트에 넣을 이름 글자 수 (너무 길면 느려지고 지어내기 쉬움)
VOCAB_REFRESH = 300    # 5분마다 설치된 게임·프로그램 이름을 다시 넣음

# 설정 창의 이름 -> 실제 모델 (faster-whisper 버전과 상관없이 받을 수 있게 저장소 이름으로)
MODEL_IDS = {"large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
             "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
             # 한국어 Zeroth 자료로 더 학습한 터보 (처음 한 번 약 3.2GB 받음)
             "large-v3-turbo-ko": "ghost613/faster-whisper-large-v3-turbo-korean"}


def model_id(size: str) -> str:
    return MODEL_IDS.get(size, size)


def build_prompt(names: list[str]) -> str:
    """'클로드, 유튜브 켜줘 … 유희왕 마스터 듀얼, 배틀그라운드, 디스코드.' 처럼 이름을 덧붙인 힌트."""
    picked, used = [], 0
    for n in names:
        n = (n or "").strip()
        if not n or n in picked:
            continue
        if used + len(n) + 2 > VOCAB_CHARS:
            break
        picked.append(n)
        used += len(n) + 2
    return HINT + (" " + ", ".join(picked) + "." if picked else "")


class WhisperSTT:
    def __init__(self, size: str = "small"):
        self.size = size
        self._model = None
        self._lock = threading.Lock()
        self.ready = threading.Event()
        self.error: str | None = None
        self.last_ms = 0
        self._prompt = HINT
        self._prompt_at = 0.0

    def prompt(self) -> str:
        """설치된 게임·프로그램 이름, 한 번 맞춘 이름을 받아쓰기에 미리 알려 줌 ('유형 마스터 D' 방지)."""
        if time.time() - self._prompt_at > VOCAB_REFRESH:
            self._prompt_at = time.time()
            try:
                import app_finder
                names = []
                try:
                    import voice_learn
                    names = voice_learn.hint_words(8)  # 지훈님이 고쳐 말해서 배운 말을 먼저
                except Exception:  # noqa: BLE001
                    pass
                self._prompt = build_prompt(names + list(app_finder.vocab()))
            except Exception:  # noqa: BLE001
                log.exception("받아쓰기 힌트 만들기 실패")
                self._prompt = HINT
        return self._prompt

    def load(self) -> None:
        try:
            from faster_whisper import WhisperModel
            threads = max(2, min(8, (os.cpu_count() or 4) // 2))
            self._model = WhisperModel(model_id(self.size), device="cpu", compute_type="int8", cpu_threads=threads,
                                       download_root=str(models_dir() / "whisper"))
            # 첫 받아쓰기는 느리므로 미리 한 번 돌려 둠
            t = time.time()
            list(self._model.transcribe(np.zeros(16000, dtype=np.float32), language="ko", beam_size=1)[0])
            self.ready.set()
            log.info("Whisper(%s) 준비 완료 (예열 %.2f초, 스레드 %d)", self.size, time.time() - t, threads)
        except Exception as e:
            self.error = str(e)
            log.exception("Whisper 준비 실패 - Vosk 결과만 씁니다")

    def transcribe(self, audio: bytes) -> str | None:
        if not self.ready.is_set() or self._model is None:
            return None
        samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size < 16000 * 0.3:
            return None
        prompt = self.prompt()
        with self._lock:
            segments, _ = self._model.transcribe(
                samples, language="ko", beam_size=1, best_of=1, temperature=0.0,
                condition_on_previous_text=False, initial_prompt=prompt, vad_filter=False,
                without_timestamps=True)
            t = time.time()
            text = " ".join(s.text.strip() for s in segments).strip()
            self.last_ms = int((time.time() - t) * 1000)
        if not text or any(h in text for h in HALLUCINATIONS) or text == HINT:
            return None
        if len(text) >= 12 and text.rstrip(".") in prompt:  # 힌트를 그대로 따라 적은 것
            return None
        return text
