"""받아쓰기 엔진 비교 ("클로드, 받아쓰기 비교해줘").

지훈님이 정해진 문장 몇 개를 따라 읽으면, 그 녹음을 이 컴퓨터에서 받아쓰기 모델 여러 개로
똑같이 받아써 보고 '얼마나 빠른지(ms)'와 '얼마나 정확한지(글자 오류율)'를 잽니다.
녹음은 이 컴퓨터(%APPDATA%\\ClaudeVoice\\stt_bench)에만 저장되고 어디로도 보내지 않습니다.
처음 재는 모델은 그 모델 파일만 받습니다 (코드가 아니라 모델 가중치).
"""
from __future__ import annotations

import csv
import gc
import logging
import re
import time
import wave
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

log = logging.getLogger("stt_bench")

SENTENCES = [
    "클로드 유희왕 마스터 듀얼 열어줘",
    "커스포지에서 더지랜드 켜줘",
    "유튜브에서 로파이 음악 틀어줘",
    "민수한테 카톡으로 조금 늦는다고 보내줘",
    "볼륨 조금만 줄여줘",
    "왜 말귀를 못 알아들어",
]
ORDINALS = ["첫 번째", "두 번째", "세 번째", "네 번째", "다섯 번째", "여섯 번째", "일곱 번째", "여덟 번째"]

# 비교할 후보 (설정 창 이름). 지금 쓰는 모델은 항상 맨 앞에 들어감.
CANDIDATES = ["small", "large-v3-turbo", "large-v3-turbo-ko"]
LABELS = {"base": "기본 빠른 모델", "small": "스몰", "medium": "미디엄",
          "large-v3-turbo": "터보", "turbo": "터보", "large-v3-turbo-ko": "한국어 터보"}
CLOSE_CER = 0.03          # 정확도 차이가 3%p 안이면 더 빠른 쪽을 고름
MIN_AUDIO_SEC = 0.4
STOP_WORDS = ("그만", "취소", "멈춰", "중지", "그만해")


def label(size: str) -> str:
    return LABELS.get(size, size)


def _has_batchim(word: str) -> bool:
    c = (word or " ")[-1]
    if "가" <= c <= "힣":
        return (ord(c) - 0xAC00) % 28 != 0
    return c.lower() in "lmnr0136789"


def eun(word: str) -> str:
    return word + ("은" if _has_batchim(word) else "는")


def i_ga(word: str) -> str:
    return word + ("이" if _has_batchim(word) else "가")


def euro(word: str) -> str:
    c = (word or " ")[-1]
    rieul = "가" <= c <= "힣" and (ord(c) - 0xAC00) % 28 == 8
    return word + ("으로" if _has_batchim(word) and not rieul else "로")


def _norm(s: str) -> str:
    s = (s or "").lower()
    return re.sub(r"[\s\.,!?~'\"·:;\-]", "", s)


def cer(ref: str, hyp: str) -> float:
    """글자 오류율 (띄어쓰기·문장부호 무시). 0 = 완벽, 1 = 전부 틀림 (넘으면 1로 자름)."""
    r, h = _norm(ref), _norm(hyp)
    if not r:
        return 0.0 if not h else 1.0
    prev = list(range(len(h) + 1))
    for i, rc in enumerate(r, 1):
        cur = [i] + [0] * len(h)
        for j, hc in enumerate(h, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rc != hc))
        prev = cur
    return min(1.0, prev[-1] / len(r))


@dataclass
class Result:
    size: str
    ms: list[int] = field(default_factory=list)
    errors: list[float] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    load_sec: float = 0.0
    failed: str = ""

    @property
    def avg_ms(self) -> int:
        return int(sum(self.ms) / len(self.ms)) if self.ms else 0

    @property
    def avg_cer(self) -> float:
        return sum(self.errors) / len(self.errors) if self.errors else 1.0

    @property
    def accuracy_pct(self) -> int:
        return max(0, round((1 - self.avg_cer) * 100))


def pick_best(results: list[Result]) -> Result | None:
    ok = [r for r in results if not r.failed and r.ms]
    if not ok:
        return None
    best_cer = min(r.avg_cer for r in ok)
    close = [r for r in ok if r.avg_cer <= best_cer + CLOSE_CER]
    return min(close, key=lambda r: r.avg_ms)


def candidates(current: str | None) -> list[str]:
    out = [current] if current else []
    for c in CANDIDATES:
        if c not in out and not (c == "large-v3-turbo" and current == "turbo"):
            out.append(c)
    return out


def summary_line(results: list[Result], best: Result | None, current: str | None) -> str:
    parts = []
    for r in results:
        if r.failed:
            parts.append(f"{eun(label(r.size))} 준비하지 못했어요")
        else:
            parts.append(f"{eun(label(r.size))} 한 문장에 {r.avg_ms / 1000:.1f}초, 정확도 {r.accuracy_pct}퍼센트")
    msg = ". ".join(parts) + "."
    if not best:
        return msg + " 비교할 수 있는 결과가 없어요."
    if best.size == current:
        return msg + f" 지금 쓰는 {i_ga(label(best.size))} 제일 나아요. 그대로 둘게요."
    return msg + f" {i_ga(label(best.size))} 제일 나아요. 이걸로 바꿀까요?"


def save_wav(path: Path, audio: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(audio)


def run(clips: list[tuple[str, bytes]], sizes: list[str], out_dir: Path,
        make_stt=None, reuse: dict | None = None, on_progress=None) -> list[Result]:
    """clips: [(정답 문장, 16kHz 16bit mono)]. sizes: 비교할 모델. reuse: {size: 이미 준비된 WhisperSTT}."""
    if make_stt is None:
        from stt import WhisperSTT as make_stt  # noqa: N813
    reuse = reuse or {}
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[Result] = []
    for size in sizes:
        res = Result(size)
        results.append(res)
        if on_progress:
            on_progress(size)
        eng = reuse.get(size)
        own = eng is None
        try:
            if own:
                t = time.time()
                eng = make_stt(size)
                eng.load()
                res.load_sec = round(time.time() - t, 1)
                if not eng.ready.is_set():
                    res.failed = (eng.error or "준비 실패")[:200]
                    continue
            for ref, audio in clips:
                t = time.time()
                text = eng.transcribe(audio) or ""
                res.ms.append(int((time.time() - t) * 1000))
                res.texts.append(text)
                res.errors.append(cer(ref, text))
        except Exception as e:  # noqa: BLE001
            log.exception("%s 재기 실패", size)
            res.failed = str(e)[:200]
        finally:
            if own and eng is not None:
                eng._model = None  # 메모리 돌려주기 (다음 모델이 들어갈 자리)
                gc.collect()
        log.info("받아쓰기 비교 %s: %d ms, 정확도 %d%% %s", size, res.avg_ms, res.accuracy_pct, res.failed)
    write_csv(out_dir / "stt_benchmark.csv", clips, results)
    return results


def write_csv(path: Path, clips, results: list[Result]) -> None:
    new = not path.exists()
    now = datetime.now().isoformat(timespec="seconds")
    try:
        with path.open("a", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["시각", "모델", "정답 문장", "받아쓴 글", "받아쓰기_ms", "글자오류율", "모델준비_초", "실패"])
            for r in results:
                if r.failed:
                    w.writerow([now, r.size, "", "", "", "", r.load_sec, r.failed])
                    continue
                for (ref, _), text, ms, e in zip(clips, r.texts, r.ms, r.errors):
                    w.writerow([now, r.size, ref, text, ms, round(e, 3), r.load_sec, ""])
    except OSError:
        log.exception("비교 결과 저장 실패")


class Session:
    """문장을 하나씩 보여 주고 녹음을 모읍니다. assistant 가 소리 조각을 넘겨 줍니다."""

    def __init__(self, sentences: list[str] | None = None):
        self.sentences = list(sentences or SENTENCES)
        self.clips: list[tuple[str, bytes]] = []
        self.asked_at = time.time()
        self.running = False   # 녹음을 다 받고 재는 중

    @property
    def index(self) -> int:
        return len(self.clips)

    @property
    def done(self) -> bool:
        return self.index >= len(self.sentences)

    def current(self) -> str:
        return self.sentences[self.index]

    def prompt(self) -> str:
        n = ORDINALS[self.index] if self.index < len(ORDINALS) else f"{self.index + 1}번째"
        return f"{n} 문장이에요. {self.current()}"

    def add(self, audio: bytes) -> bool:
        """쓸 만한 녹음이면 받고 True."""
        if len(audio) < int(16000 * 2 * MIN_AUDIO_SEC):
            return False
        self.clips.append((self.current(), audio))
        self.asked_at = time.time()
        return True
