"""마이크 듣기.

Vosk(가벼운 한국어 음성인식, 인터넷 불필요)가 항상 켜져서 말을 문장 단위로 끊고
호출어를 찾습니다. 호출어가 들리거나 대화 중일 때만 그 문장을 Whisper 로 다시
정확하게 받아씁니다. 녹음은 어디에도 저장하거나 보내지 않습니다.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("audio")
RATE = 16000
BLOCK = 800  # 0.05초 단위 (말 끝을 더 촘촘히 확인)
PRE_ROLL = 8  # 말 시작 앞 0.4초도 같이 보냄


def high_ratio(samples: np.ndarray, rate: int = RATE, cut: float = 1000.0) -> float:
    """소리 에너지 중 cut(Hz) 이상이 차지하는 비율 (0~1)."""
    if samples.size < 16:
        return 0.0
    spec = np.abs(np.fft.rfft(samples)) ** 2
    freqs = np.fft.rfftfreq(samples.size, 1.0 / rate)
    total = float(spec.sum()) or 1.0
    return float(spec[freqs >= cut].sum()) / total


class ClapDetector:
    """박수 두 번(짝짝)을 알아챔. 내 컴퓨터 안에서 소리 크기만 보고, 아무것도 저장하지 않음.

    박수는 갑자기 커졌다가 0.1초 안에 바로 작아지는 소리라서, 길게 이어지는 말소리와 구별됩니다.
    """

    def __init__(self, gap_min: float = 0.12, gap_max: float = 0.6, cooldown: float = 2.0):
        self.gap_min, self.gap_max, self.cooldown = gap_min, gap_max, cooldown
        self._prev = 0.0
        self._peak = 0.0          # 확인 중인 큰 소리의 크기
        self._peak_at = 0.0
        self._wait = 0            # 큰 소리 뒤 몇 칸째인지
        self._last_clap = 0.0
        self._fired = -1e9

    def feed(self, rms: float, noise: float, now: float, bright: float = 1.0) -> bool:
        """bright: 큰 소리 중 1kHz 이상 높은 소리 비율. 박수는 높고, 책상 두드림·문 닫힘은 낮음."""
        loud = max(noise * 10, 2500.0)
        fired = False
        if self._peak:
            self._wait += 1
            if rms < self._peak * 0.35:  # 금방 작아짐 = 박수
                if self._last_clap and self.gap_min <= self._peak_at - self._last_clap <= self.gap_max \
                        and now - self._fired > self.cooldown:
                    fired = True
                    self._fired = now
                    self._last_clap = 0.0
                else:
                    self._last_clap = self._peak_at
                self._peak = 0.0
            elif self._wait >= 3:        # 0.15초 넘게 큰 소리 = 말소리나 음악
                self._peak = 0.0
                self._last_clap = 0.0
        elif rms > loud and rms > self._prev * 2.5 and bright >= 0.45:
            self._peak, self._peak_at, self._wait = rms, now, 0
        self._prev = rms
        return fired


@dataclass
class Segment:
    text: str           # Vosk 가 들은 글자
    audio: bytes        # 16kHz 16bit mono
    started: float
    ended: float
    voice_end: float = 0.0  # 마지막으로 목소리가 들린 시각 (반응 시간 재기용)


class Listener(threading.Thread):
    """문장이 끝날 때마다 on_segment(Segment), 말하는 도중 on_partial(str) 을 부릅니다."""

    def __init__(self, model_path: str, on_segment, on_partial=None, device=None, is_muted=None,
                 end_silence: float = 0.8, on_clap=None):
        super().__init__(daemon=True, name="listener")
        self.on_clap = on_clap
        self._clap = ClapDetector()
        self.model_path = model_path
        self.on_segment = on_segment
        self.on_partial = on_partial
        self.device = device
        self.is_muted = is_muted or (lambda: False)
        self._q: queue.Queue[bytes] = queue.Queue(maxsize=200)
        self._stop = threading.Event()
        self.paused = threading.Event()
        self.level = 0.0          # 화면 파형 표시용 (0~1)
        self.last_voice = 0.0     # 마지막으로 사람 목소리 크기가 들린 시각
        self._noise = 300.0
        self.error: str | None = None
        # 목소리가 이 시간만큼 끊기면 문장이 끝난 걸로 봄.
        # Vosk 는 0.5초쯤 쉬면 혼자 문장을 끊어 버리는데, 그때 바로 대답하면
        # 말하다 잠깐 숨 쉬는 사이에 끊겨요. 그래서 Vosk 가 끊은 조각은 모아 두고
        # 이 시간만큼 조용할 때 한꺼번에 넘깁니다.
        self.end_silence = end_silence

    def _callback(self, indata, frames, time_info, status):
        try:
            self._q.put_nowait(bytes(indata))
        except queue.Full:
            pass

    def stop(self):
        self._stop.set()

    def run(self):
        try:
            import sounddevice as sd
            from vosk import KaldiRecognizer, Model, SetLogLevel
            SetLogLevel(-1)
            model = Model(self.model_path)
        except Exception as e:
            self.error = f"음성인식 준비 실패: {e}"
            log.exception(self.error)
            return

        def new_rec():
            r = KaldiRecognizer(model, RATE)
            r.SetWords(False)
            return r

        rec = new_rec()
        buf = bytearray()
        pre: deque[bytes] = deque(maxlen=PRE_ROLL)
        in_speech = False
        seg_start = time.time()
        seg_last_voice = 0.0
        last_partial = ""
        held: list[str] = []  # Vosk 가 먼저 끊은 조각 (아직 말이 이어질 수 있음)

        def emit(text: str):
            nonlocal in_speech, last_partial
            parts = [t for t in held + [text] if t]
            held.clear()
            text = " ".join(parts)
            audio = bytes(buf)
            buf.clear()
            pre.clear()
            in_speech = False
            last_partial = ""
            if text:
                self.on_segment(Segment(text, audio, seg_start, time.time(), seg_last_voice or time.time()))

        while not self._stop.is_set():
            try:
                with sd.RawInputStream(samplerate=RATE, blocksize=BLOCK, dtype="int16", channels=1,
                                       device=self.device, callback=self._callback):
                    log.info("마이크 듣기 시작 (장치: %s)", self.device or "기본")
                    self.error = None
                    while not self._stop.is_set():
                        try:
                            data = self._q.get(timeout=0.5)
                        except queue.Empty:
                            continue
                        now = time.time()
                        samples = np.frombuffer(data, dtype=np.int16).astype(np.float32)
                        rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
                        # 주변 소음 크기를 천천히 따라감
                        if not in_speech and rms < self._noise * 2:
                            self._noise = 0.95 * self._noise + 0.05 * max(rms, 50)
                        self.level = min(1.0, rms / max(self._noise * 8, 2000))
                        if self.paused.is_set() or self.is_muted():
                            # 내가 말하는 동안에는 내 목소리를 듣지 않음
                            if buf or last_partial or held:
                                held.clear()
                                rec = new_rec()
                                buf.clear()
                                in_speech = False
                            last_partial = ""
                            continue
                        if self.on_clap and self._clap.feed(rms, self._noise, now,
                                                            high_ratio(samples) if rms > 2500 else 1.0):
                            try:
                                self.on_clap()
                            except Exception:  # noqa: BLE001
                                log.exception("박수 호출 처리 실패")
                        voiced = rms > self._noise * 2.5 and rms > 300
                        if voiced:
                            self.last_voice = now
                            seg_last_voice = now
                        if not in_speech:
                            if voiced:
                                in_speech = True
                                seg_start = now - BLOCK / RATE * len(pre)
                                buf.extend(b"".join(pre))
                                pre.clear()
                            else:
                                pre.append(data)
                        if in_speech:
                            buf.extend(data)
                        if rec.AcceptWaveform(data):
                            got = json.loads(rec.Result()).get("text", "").strip()
                            if not in_speech:
                                emit(got)
                                continue
                            # Vosk 가 먼저 끊어도 아직 넘기지 않고 모아 둠 (말 끊김 방지)
                            if got:
                                held.append(got)
                            last_partial = ""
                        else:
                            part = json.loads(rec.PartialResult()).get("partial", "").strip()
                            if part and part != last_partial:
                                last_partial = part
                                if self.on_partial:
                                    self.on_partial(" ".join(held + [part]))
                        # 정해 둔 시간만큼 조용하면 문장이 끝난 것
                        silent_for = now - seg_last_voice
                        if (last_partial or held) and in_speech and silent_for >= self.end_silence:
                            tail = json.loads(rec.FinalResult()).get("text", "").strip() or last_partial
                            emit(tail)
                            rec = new_rec()
                            continue
                        # 너무 긴 문장은 끊어 줌 (15초)
                        if len(buf) > RATE * 2 * 15:
                            emit(json.loads(rec.FinalResult()).get("text", "").strip() or last_partial)
                            rec = new_rec()
            except Exception as e:
                self.error = f"마이크를 열 수 없어요: {e}"
                log.warning(self.error)
                time.sleep(3)  # 마이크가 다시 연결될 때까지 기다렸다가 재시도


def list_input_devices() -> list[tuple[int, str]]:
    try:
        import sounddevice as sd
        out = []
        for i, d in enumerate(sd.query_devices()):
            if d.get("max_input_channels", 0) > 0:
                out.append((i, d["name"]))
        return out
    except Exception:
        return []
