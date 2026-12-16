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
    "유튜브에서 님도 하셈 부거 나옴 틀어줘",
    "유튜브 일시정지",
    "크롬 창 닫고 유튜브 앱에서 틀어줘",
    "볼륨 조금만 줄여줘",
    "카톡 온 거 읽어줘",
    "내일 아침 7시에 깨워줘",
]
# 같은 말을 빠르게·대충 한 번 더 (말이 빨라지거나 뭉개질 때 잘 못 듣는 문제를 재려고)
FAST_PREFIX = "빠르게: "
FAST_SENTENCES = [FAST_PREFIX + t for t in (
    "유튜브에서 님도 하셈 부거 나옴 틀어줘",
    "유튜브 일시정지",
    "볼륨 조금만 줄여줘",
    "커스포지에서 더지랜드 켜줘",
)]


def ref_text(sentence: str) -> str:
    """정답 글자 (빠르게 읽기 표시는 뺌)."""
    return sentence[len(FAST_PREFIX):] if sentence.startswith(FAST_PREFIX) else sentence


ORDINALS = ["첫 번째", "두 번째", "세 번째", "네 번째", "다섯 번째", "여섯 번째", "일곱 번째", "여덟 번째",
            "아홉 번째", "열 번째", "열한 번째", "마지막"]

# 비교할 후보 (설정 창 이름). 지금 쓰는 모델은 항상 맨 앞에 들어감.
CANDIDATES = ["small", "large-v3-turbo", "large-v3-turbo-ko"]
LABELS = {"base": "기본 빠른 모델", "small": "스몰", "medium": "미디엄",
          "large-v3-turbo": "터보", "turbo": "터보", "large-v3-turbo-ko": "한국어 터보",
          "deepgram": "딥그램", "deepgram-agc": "딥그램(음량 자동 소리)", "deepgram-noterms": "딥그램(힌트 없이)"}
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
    fixed: list[float] = field(default_factory=list)   # 지훈님 낱말로 고친 뒤 글자 오류율

    @property
    def fixed_pct(self) -> int:
        return max(0, round((1 - (sum(self.fixed) / len(self.fixed) if self.fixed else 1.0)) * 100))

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
    gap = fast_gap(results)
    if gap:
        msg += " " + gap
    if not best:
        return msg + " 비교할 수 있는 결과가 없어요."
    if best.size == current or (best.size.startswith("deepgram") and current == "deepgram"):
        return msg + f" 지금 쓰는 {i_ga(label(best.size))} 제일 나아요. 그대로 둘게요."
    if best.size.startswith("deepgram"):
        return msg + f" {i_ga(label(best.size))} 제일 나아요. 자세한 건 결과 파일에 남겼어요."
    return msg + f" {i_ga(label(best.size))} 제일 나아요. 이걸로 바꿀까요?"


def fast_gap(results: list[Result], clips: list | None = None) -> str:
    """빠르게 읽은 문장에서 정확도가 얼마나 떨어지는지 (제일 나은 엔진 기준). 차이가 작거나 모르면 ""."""
    refs = [r for r, _ in (clips or _LAST_CLIPS)]
    if not refs or not any(r.startswith(FAST_PREFIX) for r in refs):
        return ""
    ok = [r for r in results if not r.failed and len(r.errors) == len(refs)]
    if not ok:
        return ""
    best = min(ok, key=lambda r: r.avg_cer)
    fast = [e for ref, e in zip(refs, best.errors) if ref.startswith(FAST_PREFIX)]
    slow = [e for ref, e in zip(refs, best.errors) if not ref.startswith(FAST_PREFIX)]
    if not fast or not slow:
        return ""
    drop = round((sum(fast) / len(fast) - sum(slow) / len(slow)) * 100)
    if drop < 5:
        return "빠르게 말해도 정확도가 거의 그대로예요."
    return f"빠르게 말하면 정확도가 {drop}퍼센트 떨어져요."


_LAST_CLIPS: list = []


def save_wav(path: Path, audio: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(audio)


def _fix(text: str, names: list[str] | None) -> str:
    try:
        import correct
        return correct.local_fix(text, names)
    except Exception:  # noqa: BLE001
        return text


def run(clips: list[tuple[str, bytes]], sizes: list[str], out_dir: Path,
        make_stt=None, reuse: dict | None = None, on_progress=None,
        extra: dict | None = None, agc_clips: list[bytes] | None = None,
        names: list[str] | None = None) -> list[Result]:
    """clips: [(정답 문장, 16kHz 16bit mono)]. sizes: 비교할 모델. reuse: {size: 이미 준비된 WhisperSTT}.

    extra: {이름: 이미 준비된 엔진} (예: 딥그램). 이름이 '-agc' 로 끝나면 agc_clips(자동 음량 거친 소리)로 잼.
    names: 지훈님 낱말 (고친 뒤 정확도를 따로 잼)."""
    _LAST_CLIPS[:] = list(clips)
    results = _run_whisper(clips, sizes, out_dir, make_stt, reuse, on_progress, names)
    for name, eng in (extra or {}).items():
        res = Result(name)
        results.append(res)
        audios = agc_clips if name.endswith("-agc") and agc_clips else [a for _, a in clips]
        try:
            for (ref, _), audio in zip(clips, audios):
                t = time.time()
                text = eng.transcribe(audio) or ""
                res.ms.append(int((time.time() - t) * 1000))
                res.texts.append(text)
                res.errors.append(cer(ref_text(ref), text))
                res.fixed.append(cer(ref_text(ref), _fix(text, names)))
        except Exception as e:  # noqa: BLE001
            log.exception("%s 재기 실패", name)
            res.failed = str(e)[:200]
        log.info("받아쓰기 비교 %s: %d ms, 정확도 %d%% (고친 뒤 %d%%) %s", name, res.avg_ms, res.accuracy_pct,
                 res.fixed_pct, res.failed)
    write_csv(out_dir / "stt_benchmark.csv", clips, results)
    return results


def _run_whisper(clips, sizes, out_dir, make_stt, reuse, on_progress, names) -> list[Result]:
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
                res.errors.append(cer(ref_text(ref), text))
                res.fixed.append(cer(ref_text(ref), _fix(text, names)))
        except Exception as e:  # noqa: BLE001
            log.exception("%s 재기 실패", size)
            res.failed = str(e)[:200]
        finally:
            if own and eng is not None:
                eng._model = None  # 메모리 돌려주기 (다음 모델이 들어갈 자리)
                gc.collect()
        log.info("받아쓰기 비교 %s: %d ms, 정확도 %d%% %s", size, res.avg_ms, res.accuracy_pct, res.failed)
    return results


def write_csv(path: Path, clips, results: list[Result]) -> None:
    new = not path.exists()
    now = datetime.now().isoformat(timespec="seconds")
    try:
        with path.open("a", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["시각", "모델", "정답 문장", "받아쓴 글", "받아쓰기_ms", "글자오류율", "모델준비_초", "실패",
                            "고친뒤_오류율", "빠르게"])
            for r in results:
                if r.failed:
                    w.writerow([now, r.size, "", "", "", "", r.load_sec, r.failed])
                    continue
                fixed = r.fixed or [None] * len(r.errors)
                for (ref, _), text, ms, e, fx in zip(clips, r.texts, r.ms, r.errors, fixed):
                    w.writerow([now, r.size, ref_text(ref), text, ms, round(e, 3), r.load_sec, "",
                                "" if fx is None else round(fx, 3), "예" if ref.startswith(FAST_PREFIX) else ""])
    except OSError:
        log.exception("비교 결과 저장 실패")


class Session:
    """문장을 하나씩 보여 주고 녹음을 모읍니다. assistant 가 소리 조각을 넘겨 줍니다."""

    def __init__(self, sentences: list[str] | None = None):
        self.sentences = list(sentences or (SENTENCES + FAST_SENTENCES))
        self.clips: list[tuple[str, bytes]] = []
        self.agc: list[bytes] = []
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
        cur = self.current()
        if cur.startswith(FAST_PREFIX):
            return f"{n} 문장은 평소보다 빠르게, 대충 말해 주세요. {ref_text(cur)}"
        return f"{n} 문장이에요. {cur}"

    def add(self, audio: bytes, agc: bytes | None = None) -> bool:
        """쓸 만한 녹음이면 받고 True. audio = 원래 소리, agc = 자동 음량을 거친 소리 (비교용)."""
        if len(audio) < int(16000 * 2 * MIN_AUDIO_SEC):
            return False
        self.clips.append((self.current(), audio))
        self.agc.append(agc or audio)
        self.asked_at = time.time()
        return True


def save_clips(out: Path, clips: list[tuple[str, bytes]], agc: list[bytes] | None = None) -> None:
    """녹음과 정답을 이 PC 에 남김 (나중에 같은 녹음으로 다시 잴 수 있게)."""
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    for i, (ref, audio) in enumerate(clips, 1):
        save_wav(out / f"clip_{i}.wav", audio)
        if agc and i <= len(agc) and agc[i - 1] != audio:
            save_wav(out / f"clip_{i}_agc.wav", agc[i - 1])
        lines.append(f"clip_{i}.wav\t{ref}")
    (out / "clips.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_clips(folder: Path) -> tuple[list[tuple[str, bytes]], list[bytes]]:
    clips, agc = [], []
    for ln in (folder / "clips.tsv").read_text(encoding="utf-8").splitlines():
        if "\t" not in ln:
            continue
        name, ref = ln.split("\t", 1)
        with wave.open(str(folder / name), "rb") as w:
            audio = w.readframes(w.getnframes())
        clips.append((ref, audio))
        a = folder / name.replace(".wav", "_agc.wav")
        if a.exists():
            with wave.open(str(a), "rb") as w:
                agc.append(w.readframes(w.getnframes()))
        else:
            agc.append(audio)
    return clips, agc


def main(argv: list[str] | None = None) -> int:
    """저장해 둔 녹음으로 다시 재기 (이 PC 의 무료 모델만):
    python stt_bench.py <stt_bench 폴더> [모델 ...]"""
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(main.__doc__)
        return 2
    folder = Path(args[0])
    sizes = args[1:] or candidates("small")
    clips, _ = load_clips(folder)
    res = run(clips, sizes, folder)
    for r in res:
        print(f"{r.size}\t{r.avg_ms} ms\t정확도 {r.accuracy_pct}%\t고친 뒤 {r.fixed_pct}%\t{r.failed}")
    print(fast_gap(res, clips))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
