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

HINT = "클로드, 유튜브 켜줘, 게임 켜줘, 마인크래프트, 저장해줘, 컴퓨터 꺼줘, 알림 맞춰줘, 볼륨 올려줘, 타이머."


class WhisperSTT:
    def __init__(self, size: str = "small"):
        self.size = size
        self._model = None
        self._lock = threading.Lock()
        self.ready = threading.Event()
        self.error: str | None = None
        self.last_ms = 0

    def load(self) -> None:
        try:
            from faster_whisper import WhisperModel
            threads = max(2, min(8, (os.cpu_count() or 4) // 2))
            self._model = WhisperModel(self.size, device="cpu", compute_type="int8", cpu_threads=threads,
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
        with self._lock:
            segments, _ = self._model.transcribe(
                samples, language="ko", beam_size=1, best_of=1, temperature=0.0,
                condition_on_previous_text=False, initial_prompt=HINT, vad_filter=False,
                without_timestamps=True)
            t = time.time()
            text = " ".join(s.text.strip() for s in segments).strip()
            self.last_ms = int((time.time() - t) * 1000)
        if not text or any(h in text for h in HALLUCINATIONS) or text == HINT:
            return None
        return text
