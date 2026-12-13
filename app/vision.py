"""웹캠 손동작 (미리보기 기능, 기본은 꺼짐).

설정에서 "webcam_gestures": true 로 켜고, installer/웹캠_손동작_설치.bat 으로 필요한 것을 깔아야 동작합니다.
웹캠 화면은 컴퓨터 안에서만 쓰고 저장하거나 보내지 않습니다.

손동작 (구글 MediaPipe 손동작 인식, Apache 2.0):
  손바닥 펴기(0.5초)   -> 말 멈추고 닫기
  엄지 위 / 엄지 아래   -> 소리 키우기 / 줄이기
  브이(V)              -> "클로드" 라고 부른 것처럼 듣기 시작
새 손동작은 GESTURES 에 한 줄 추가하면 됩니다 (다른 모듈도 같은 방식으로 붙일 수 있게 on_gesture 하나만 씀).
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable

log = logging.getLogger("vision")

# MediaPipe 이름 -> 비서 동작
GESTURES = {
    "Open_Palm": "stop",
    "Thumb_Up": "vol_up",
    "Thumb_Down": "vol_down",
    "Victory": "wake",
}
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/gesture_recognizer/"
             "gesture_recognizer/float16/1/gesture_recognizer.task")


class GestureDebounce:
    """같은 손동작이 hold 초 이상 이어져야 한 번 실행, 실행 뒤 cooldown 초는 무시 (잘못 켜짐 방지)."""

    def __init__(self, hold: float = 0.5, cooldown: float = 1.5, min_score: float = 0.6):
        self.hold, self.cooldown, self.min_score = hold, cooldown, min_score
        self._cur: str | None = None
        self._since = 0.0
        self._fired_at = -1e9

    def feed(self, name: str | None, score: float, now: float) -> str | None:
        if not name or name not in GESTURES or score < self.min_score:
            self._cur = None
            return None
        if name != self._cur:
            self._cur, self._since = name, now
            return None
        if now - self._since >= self.hold and now - self._fired_at >= self.cooldown:
            self._fired_at = now
            self._since = now  # 계속 들고 있으면 cooldown 마다 한 번씩 (볼륨 연속 조절)
            return GESTURES[name]
        return None


class GestureWatcher:
    def __init__(self, on_gesture: Callable[[str], None], model_dir: Path, camera: int = 0, fps: float = 12.0):
        self.on_gesture = on_gesture
        self.model_path = Path(model_dir) / "gesture_recognizer.task"
        self.camera = camera
        self.fps = fps
        self._stop = threading.Event()
        self.debounce = GestureDebounce()

    def available(self) -> tuple[bool, str]:
        try:
            import cv2  # noqa: F401
            import mediapipe  # noqa: F401
        except Exception:
            return False, "웹캠 손동작 프로그램이 안 깔려 있어요 (installer/웹캠_손동작_설치.bat)"
        if not self.model_path.exists():
            return False, "손동작 모델 파일이 없어요 (installer/웹캠_손동작_설치.bat)"
        return True, ""

    def start(self) -> bool:
        ok, why = self.available()
        if not ok:
            log.warning(why)
            return False
        threading.Thread(target=self._run, daemon=True, name="gestures").start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        try:
            import cv2
            import mediapipe as mp
            from mediapipe.tasks import python as mp_tasks
            from mediapipe.tasks.python import vision as mp_vision
        except Exception as e:  # 판마다 모듈 위치가 달라서
            log.warning("MediaPipe 불러오기 실패: %s", e)
            return
        try:
            opts = mp_vision.GestureRecognizerOptions(
                base_options=mp_tasks.BaseOptions(model_asset_path=str(self.model_path)),
                running_mode=mp_vision.RunningMode.VIDEO, num_hands=1)
            rec = mp_vision.GestureRecognizer.create_from_options(opts)
        except Exception as e:
            log.warning("손동작 인식 준비 실패: %s", e)
            return
        cap = cv2.VideoCapture(self.camera, cv2.CAP_DSHOW) if hasattr(cv2, "CAP_DSHOW") else cv2.VideoCapture(self.camera)
        if not cap.isOpened():
            log.warning("웹캠을 열 수 없어요")
            return
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
        log.info("웹캠 손동작 켜짐")
        t0 = time.monotonic()
        last_ms = -1
        gap = 1.0 / self.fps
        try:
            while not self._stop.is_set():
                start = time.monotonic()
                ok, frame = cap.read()
                if not ok:
                    time.sleep(0.5)
                    continue
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                ts_ms = max(last_ms + 1, int((time.monotonic() - t0) * 1000))  # 시각은 늘 커져야 함
                last_ms = ts_ms
                res = rec.recognize_for_video(img, ts_ms)
                name, score = None, 0.0
                if res.gestures and res.gestures[0]:
                    top = res.gestures[0][0]
                    name, score = top.category_name, top.score
                action = self.debounce.feed(name, score, time.monotonic())
                if action:
                    log.info("손동작: %s -> %s", name, action)
                    try:
                        self.on_gesture(action)
                    except Exception:
                        log.exception("손동작 처리 실패")
                time.sleep(max(0.0, gap - (time.monotonic() - start)))
        finally:
            cap.release()
            rec.close()
