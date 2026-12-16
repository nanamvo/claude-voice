"""듣기 값 자동 맞춤 — 사용자가 민감도 같은 걸 손대지 않아도 되게.

2026-12-16 지훈: "민감도 조정 이런건 내가 안건드려도 되게 해".
Claude 앱처럼 따로 설정하지 않아도 알아듣게, 아래 세 가지를 쓰면서 스스로 맞춥니다.

1) 마이크 민감도: 지금 방의 잡음 크기와, 사용자가 실제로 말하는 크기의 차이(신호 대 잡음)를 보고 정함.
   조용한 방에서 작게 말하면 민감하게, 시끄러우면 덜 민감하게. 잘못 깨어남이 잦으면 조금 낮춤.
2) 말 끝 기다리는 시간: 사용자가 문장 중간에 쉬는 길이를 배워서 그보다 조금 길게 기다림.
   말이 끝난 줄 알고 넘겼는데 0.7초 안에 바로 말이 이어지면(말이 잘린 것) 조금씩 늘리고,
   잘 되면 천천히 원래대로.
3) 호출어 확인 기준: '클로드'를 못 알아듣고 금방 다시 부르면 조금 너그럽게, 잘못 깨어나면 조금 엄격하게.

배운 값은 이 PC 의 %APPDATA%\\ClaudeVoice\\autotune.json 에만 둡니다 (숫자만, 소리·글자는 안 남김).
설정의 '듣기 값 자동으로 맞추기'를 끄면 예전처럼 설정 창에 적은 값을 그대로 씁니다.
"""
from __future__ import annotations

import json
import logging
import threading
import time

log = logging.getLogger("autotune")


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


class AutoTune:
    END_MIN, END_MAX = 0.6, 1.4
    BASE_END = 0.8
    CUT_GAP = 0.7          # 넘긴 뒤 이 안에 말이 다시 시작되면 '잘림'
    SAVE_EVERY = 20.0

    def __init__(self, path=None):
        self._lock = threading.Lock()
        self._path = path
        self.pauses: list[float] = []     # 문장 안에서 쉰 길이 (최근 60개)
        self.bump = 0.0                   # 잘림 때문에 더 기다리는 시간
        self.false_wakes = 0.0            # 최근 잘못 깨어남 (천천히 줄어듦)
        self.missed_wakes = 0.0           # 최근 못 알아들은 호출 (천천히 줄어듦)
        self.snr = 6.0                    # 최근 말소리 / 잡음
        self._last_emit = 0.0
        self._near_miss_at = 0.0
        self._dirty_at = 0.0
        self._saved_at = 0.0
        self._load()

    # ------------------------------------------------------------------ 저장
    def _file(self):
        if self._path is not None:
            return self._path
        from config import data_dir
        return data_dir() / "autotune.json"

    def _load(self) -> None:
        try:
            d = json.loads(self._file().read_text(encoding="utf-8"))
            self.pauses = [float(x) for x in d.get("pauses", [])][-60:]
            self.bump = _clamp(float(d.get("bump", 0.0)), 0.0, 0.5)
            self.false_wakes = _clamp(float(d.get("false_wakes", 0.0)), 0.0, 5.0)
            self.missed_wakes = _clamp(float(d.get("missed_wakes", 0.0)), 0.0, 5.0)
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def save(self, force: bool = False) -> None:
        now = time.time()
        if not force and (not self._dirty_at or now - self._saved_at < self.SAVE_EVERY):
            return
        with self._lock:
            d = {"pauses": [round(x, 3) for x in self.pauses[-60:]], "bump": round(self.bump, 3),
                 "false_wakes": round(self.false_wakes, 2), "missed_wakes": round(self.missed_wakes, 2)}
            self._dirty_at = 0.0
            self._saved_at = now
        try:
            p = self._file()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(d), encoding="utf-8")
            tmp.replace(p)
        except OSError as e:
            log.info("자동 맞춤 저장 실패: %s", e)

    def _touch(self) -> None:
        self._dirty_at = time.time()

    # ------------------------------------------------------------------ 1) 마이크 민감도
    def note_levels(self, speech_rms: float, noise_rms: float) -> None:
        if speech_rms > 1 and noise_rms > 1:
            snr = speech_rms / noise_rms
            self.snr = self.snr * 0.9 + snr * 0.1

    def sensitivity(self) -> float:
        # 신호 대 잡음이 3배면 0.85(민감), 10배 넘으면 0.45. 잘못 깨어남이 잦으면 덜 민감하게.
        s = 0.85 - (self.snr - 3.0) * (0.40 / 7.0)
        s -= 0.05 * min(self.false_wakes, 3.0)
        return round(_clamp(s, 0.45, 0.85), 3)

    # ------------------------------------------------------------------ 2) 말 끝 기다리기
    def note_segment(self, pauses: list[float], start: float, end: float) -> None:
        """문장 하나를 넘길 때: 그 안에서 쉰 길이들, 시작·끝 시각."""
        with self._lock:
            if self._last_emit and 0 < start - self._last_emit < self.CUT_GAP:
                self.bump = min(0.5, self.bump + 0.06)
                log.info("말이 잘린 것 같아 말 끝을 더 기다림 (+%.2f초)", self.bump)
            else:
                self.bump = max(0.0, self.bump - 0.01)
            self.pauses.extend(p for p in pauses if 0.12 <= p <= 1.5)
            del self.pauses[:-60]
            self._last_emit = end
            # 잘못 깨어남·못 알아들음 기록은 문장마다 조금씩 잊음
            self.false_wakes *= 0.97
            self.missed_wakes *= 0.97
        self._touch()

    def end_silence(self, fallback: float = BASE_END) -> float:
        with self._lock:
            if len(self.pauses) >= 8:
                xs = sorted(self.pauses)
                p85 = xs[min(len(xs) - 1, int(len(xs) * 0.85))]
                target = p85 + 0.2
            else:
                target = fallback
            return round(_clamp(target + self.bump, self.END_MIN, self.END_MAX), 3)

    def more_silence(self, fallback: float = 1.4) -> float:
        return round(max(fallback, self.end_silence() + 0.5), 3)

    # ------------------------------------------------------------------ 3) 호출어
    def false_wake(self) -> None:
        self.false_wakes = min(5.0, self.false_wakes + 1.0)
        self._touch()

    def near_miss(self) -> None:
        """'클로드' 비슷하게 들렸는데 기준에 못 미쳐 무시한 때."""
        self._near_miss_at = time.time()

    def woke(self) -> None:
        """진짜로 깨어났을 때: 바로 전에 비슷한 걸 놓쳤으면, 놓친 것이었음."""
        if self._near_miss_at and time.time() - self._near_miss_at < 8:
            self.missed_wakes = min(5.0, self.missed_wakes + 1.0)
            log.info("방금 호출을 놓친 것 같아 호출어 확인을 조금 너그럽게")
            self._touch()
        self._near_miss_at = 0.0

    def wake_rescue_threshold(self, base: float = 0.7) -> float:
        t = base - 0.02 * min(self.missed_wakes, 3.0) + 0.03 * min(self.false_wakes, 3.0)
        return round(_clamp(t, 0.62, 0.8), 3)

    def wake_confirm_threshold(self, base: float = 0.75) -> float:
        # '클라우드'(0.667)는 어떤 경우에도 통과시키지 않게 0.7 아래로는 안 내림
        t = base - 0.015 * min(self.missed_wakes, 3.0) + 0.02 * min(self.false_wakes, 3.0)
        return round(_clamp(t, 0.7, 0.82), 3)

    def summary(self) -> str:
        return (f"민감도 {self.sensitivity():.2f}, 말 끝 {self.end_silence():.2f}초, "
                f"호출 확인 {self.wake_confirm_threshold():.2f}")
