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


class AutoGain:
    """마이크에서 멀리 말해도 가까이 말한 것처럼 들리게 소리를 키워 줌 (자동 음량 맞춤).

    sensitivity 0~1: 클수록 작은 목소리도 사람 말로 보고, 더 많이 키움 (설정 '마이크 민감도').
    키우기는 말소리 크기를 천천히 따라가서 정하고, 잡음만 있을 때는 더 키우지 않음."""

    TARGET = 3500.0          # 말소리를 이 정도 크기(RMS)로 맞춤

    def __init__(self, sensitivity: float = 0.6):
        self.sens = max(0.0, min(1.0, float(sensitivity)))
        self.max_gain = 1.0 + 5.0 * self.sens        # 0.6 → 최대 4배
        self.speech = 0.0                            # 최근 말소리 크기 (키우기 전)
        self.gain = 1.0

    def voiced(self, rms: float, noise: float) -> bool:
        """키우기 전 소리 크기로 '사람 말'인지 판단 (민감도가 클수록 작은 소리도)."""
        k = 2.5 - 0.8 * self.sens                    # 0.6 → 잡음의 2배
        floor = 300.0 - 200.0 * self.sens            # 0.6 → 180
        return rms > noise * k and rms > floor

    def update(self, rms: float, voiced: bool) -> float:
        if voiced:
            self.speech = rms if rms > self.speech else self.speech * 0.98 + rms * 0.02
        elif self.speech:
            self.speech *= 0.9995                     # 조용하면 아주 천천히 잊음
        want = self.TARGET / self.speech if self.speech > 1 else 1.0
        want = max(1.0, min(self.max_gain, want))
        # 갑자기 커지지 않게 부드럽게 (줄이는 건 빨리)
        self.gain = want if want < self.gain else self.gain * 0.9 + want * 0.1
        return self.gain

    @staticmethod
    def apply(data: bytes, gain: float) -> bytes:
        if gain < 1.25:          # 거의 안 키울 때는 원래 소리 그대로 (가까이서 말할 때)
            return data
        x = np.frombuffer(data, dtype=np.int16).astype(np.float32) * gain
        return np.clip(x, -32000, 32000).astype(np.int16).tobytes()


def normalize_segment(audio: bytes, target_peak: float = 26000.0, max_gain: float = 8.0) -> bytes:
    """받아쓰기로 보내기 전에 한 문장 전체 크기를 맞춤 (멀리서 작게 말한 문장도 또렷하게)."""
    if not audio:
        return audio
    x = np.frombuffer(audio, dtype=np.int16).astype(np.float32)
    if not x.size:
        return audio
    peak = float(np.percentile(np.abs(x), 99.9))
    if peak < 50:
        return audio                                  # 거의 무음: 잡음만 키우지 않음
    g = min(max_gain, target_peak / peak)
    if 0.9 < g < 1.15:
        return audio
    return np.clip(x * g, -32000, 32000).astype(np.int16).tobytes()


@dataclass
class Segment:
    text: str           # Vosk 가 들은 글자
    audio: bytes        # 16kHz 16bit mono
    started: float
    ended: float
    voice_end: float = 0.0  # 마지막으로 목소리가 들린 시각 (반응 시간 재기용)


class BargeWatch:
    """비서가 말하는 동안에도 '클로드', '클로드 그만'을 듣는 작은 귀.

    스피커 소리(비서 자기 목소리)도 마이크에 들어오므로, 말하는 동안의 평균 소리 크기를 따로 재서
    그보다 확실히 큰 소리가 섞였을 때만 '사람이 끼어들었다'고 봅니다(ratio). 무엇을 들었는지와
    ratio 를 on_barge(text, ratio) 로 넘기면, 멈출지는 비서가 지금 읽는 문장과 비교해서 정합니다.
    녹음은 어디에도 남기지 않습니다."""

    RESET_SEC = 3.0        # 사람 소리 없이 이만큼 지나면 (스피커 소리만 받아쓴 것) 비움

    def __init__(self, new_rec, on_barge):
        self.new_rec = new_rec
        self.on_barge = on_barge
        self.rec = None
        self.play = 0.0          # 말하는 동안 마이크 평균 크기 (스피커 소리 포함)
        self.frames = 0
        self.peak = 0.0          # 지금 듣는 말에서 가장 컸던 (크기 / 평균) 비율
        self.loud = 0            # 평균보다 큰 소리가 난 조각 수 (0.05초 단위)
        self.last_loud = 0.0
        self.last_text = ""

    def reset(self) -> None:
        self.rec = None
        self.play = 0.0
        self.frames = 0
        self.peak = 0.0
        self.loud = 0
        self.last_text = ""

    def feed(self, data: bytes, rms: float, now: float | None = None) -> None:
        now = now or time.time()
        if self.rec is None:
            self.rec = self.new_rec()
            self.last_loud = now
        self.frames += 1
        base = max(self.play, 150.0)
        ratio = rms / base
        # 평균은 천천히 따라가고, 사람이 크게 말하는 순간은 평균에 덜 섞음
        a = 0.2 if self.frames < 6 else (0.02 if ratio > 1.5 else 0.06)
        self.play = (1 - a) * self.play + a * rms if self.frames > 1 else rms
        if self.frames > 4 and ratio > 1.3:
            self.last_loud = now
            self.loud += 1
            self.peak = max(self.peak, ratio)
        try:
            if self.rec.AcceptWaveform(data):
                text = json.loads(self.rec.Result()).get("text", "").strip()
            else:
                text = json.loads(self.rec.PartialResult()).get("partial", "").strip()
        except Exception:  # noqa: BLE001
            text = ""
        if text and text != self.last_text:
            self.last_text = text
            try:
                # 0.25초 넘게 큰 소리가 나야 사람 말로 봄 (스피커 소리의 순간 튐은 무시)
                self.on_barge(text, self.peak if self.loud >= 5 else 0.0)
            except Exception:  # noqa: BLE001
                log.exception("끼어들기 처리 실패")
        if now - self.last_loud > self.RESET_SEC and (self.last_text or self.peak):
            self.rec = self.new_rec()
            self.peak = 0.0
            self.loud = 0
            self.last_text = ""
            self.last_loud = now


_HEADSET = ("headset", "headphone", "earphone", "earbud", "buds", "airpods", "헤드셋", "헤드폰", "이어폰",
            "hands-free", "handsfree", "wh-1000", "wf-1000", "arctis", "hyperx", "kraken", "blackshark")
_hs_cache = [0.0, False]


def output_is_headset() -> bool:
    """지금 소리가 헤드셋·이어폰으로 나가는지 (장치 이름으로 짐작). 헤드셋이면 스피커 소리가
    마이크로 거의 안 들어가서 '그만'만 말해도 멈추게 해도 안전합니다."""
    now = time.time()
    if now - _hs_cache[0] < 30:
        return _hs_cache[1]
    try:
        import sounddevice as sd
        name = str(sd.query_devices(kind="output").get("name", "")).lower()
        val = any(k in name for k in _HEADSET)
    except Exception:  # noqa: BLE001
        val = False
    _hs_cache[0], _hs_cache[1] = now, val
    return val


class Listener(threading.Thread):
    """문장이 끝날 때마다 on_segment(Segment), 말하는 도중 on_partial(str) 을 부릅니다."""

    def __init__(self, model_path: str, on_segment, on_partial=None, device=None, is_muted=None,
                 end_silence: float = 0.8, on_barge=None, sensitivity: float = 0.6):
        super().__init__(daemon=True, name="listener")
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
        self.on_barge = on_barge     # 비서가 말하는 중에 들린 말 (끼어들기)
        self.aec = None              # 메아리 제거기 (있으면 마이크 소리에서 스피커 소리를 뺌)
        self.agc = AutoGain(sensitivity)   # 멀리서 말해도 같은 크기로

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
        barge = BargeWatch(new_rec, self.on_barge) if self.on_barge else None
        was_muted = False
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
            audio = normalize_segment(bytes(buf))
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
                        ec = self.aec
                        if ec is not None:
                            data = ec.process(data)
                        now = time.time()
                        samples = np.frombuffer(data, dtype=np.int16).astype(np.float32)
                        rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
                        # 주변 소음 크기를 천천히 따라감
                        if not in_speech and rms < self._noise * 2:
                            self._noise = 0.95 * self._noise + 0.05 * max(rms, 50)
                        voiced = self.agc.voiced(rms, self._noise)
                        g = self.agc.update(rms, voiced and not self.is_muted())
                        raw = data
                        data = AutoGain.apply(data, g)
                        self.level = min(1.0, rms * g / max(self._noise * g * 8, 2000))
                        muted = self.is_muted()
                        if self.paused.is_set() or muted:
                            # 내가 말하는 동안에는 보통 문장으로는 듣지 않고, '클로드 (그만)'만 따로 들음
                            if buf or last_partial or held:
                                held.clear()
                                rec = new_rec()
                                buf.clear()
                                in_speech = False
                            last_partial = ""
                            if barge and muted and not self.paused.is_set():
                                barge.feed(raw, rms, now)   # 끼어들기는 키우기 전 소리로 (스피커 소리 키우지 않게)
                                was_muted = True
                            continue
                        if was_muted and barge:
                            barge.reset()
                            was_muted = False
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
