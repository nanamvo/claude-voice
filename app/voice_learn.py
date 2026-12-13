"""지훈님 목소리 맞춤 학습 (모두 PC 안에만 저장).

1) 고쳐 말한 것 기억하기: 잘못 받아쓴 말 -> 맞는 말 쌍을 저장해 두고, 다음부터 같은 말이 나오면 자동으로 고침.
   자주 고친 맞는 말은 받아쓰기(Whisper) 힌트에도 넣음.
2) 녹음 모으기 (동의했을 때만): 잘못 알아들은 녹음 + 맞는 문장을 voice_samples 폴더에 모음.
   나중에 이 자료로 받아쓰기 모델을 목소리에 맞게 미세조정할 수 있음. 설정에서 끄고 지울 수 있음.
"""
from __future__ import annotations

import csv
import difflib
import json
import logging
import re
import shutil
import threading
import time
import wave
from pathlib import Path

from config import data_dir
from text_utils import similarity

log = logging.getLogger("voice_learn")
_lock = threading.Lock()
MAX_PAIRS = 300
RATE = 16000


def _file() -> Path:
    return data_dir() / "corrections.json"


def samples_dir() -> Path:
    return data_dir() / "voice_samples"


def load() -> list[dict]:
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        return [p for p in d.get("pairs", []) if isinstance(p, dict) and p.get("wrong") and p.get("right")]
    except (OSError, ValueError):
        return []


def _save(pairs: list[dict]) -> None:
    pairs = sorted(pairs, key=lambda p: (-p.get("count", 1), -p.get("at", 0)))[:MAX_PAIRS]
    _file().write_text(json.dumps({"pairs": pairs}, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- 고쳐 말하기 알아채기
_NO_HEAD = r"(?:아니(?:야|요|고)?|아니 아니|그게 아니(?:고|라)|그거 말고|틀렸어|잘못 들었어)"
_DONE_ONLY = re.compile(r"^(됐어|괜찮아|필요 없어|안 해|하지 마|취소|그만|아무것도)")


def correction_of(text: str) -> str | None:
    """'아니, 유희왕 마스터 듀얼 열어줘' / '일시정지라고 했잖아' -> 고쳐 말한 부분. 아니면 None."""
    t = (text or "").strip().strip(".!?")
    m = re.match(_NO_HEAD + r"[\s,.!]+(.+)$", t)
    if m:
        rest = m.group(1).strip()
        while True:  # '아니야 그게 아니라 ...'
            m2 = re.match(_NO_HEAD + r"[\s,.!]+(.+)$", rest)
            if not m2:
                break
            rest = m2.group(1).strip()
    else:
        m = re.match(r"^(.+?)\s*(?:이)?라고\s*(?:했잖아|했다고|말했잖아|말했어|했어)(?:요)?$", t)
        if not m:
            return None
        rest = m.group(1).strip()
    rest = re.sub(r"\s*(?:이)?라고(?:요)?$", "", rest).strip()
    if len(rest.replace(" ", "")) < 2 or _DONE_ONLY.match(rest):
        return None
    return rest


def diff_pair(wrong: str, right: str) -> tuple[str, str] | None:
    """두 문장에서 달라진 부분만 뽑음 ('유형 마스터 D 열어줘' / '유희왕 마스터 듀얼 열어줘'
    -> ('유형 마스터 D', '유희왕 마스터 듀얼')). 통째로 다른 말이면 None."""
    a, b = wrong.split(), right.split()
    if not a or not b or similarity(wrong, right) < 0.35:
        return None
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    ops = [op for op in sm.get_opcodes() if op[0] != "equal"]
    if not ops:
        return None
    i1, i2 = ops[0][1], ops[-1][2]
    j1, j2 = ops[0][3], ops[-1][4]
    w, r = " ".join(a[i1:i2]).strip(), " ".join(b[j1:j2]).strip()
    if not w or not r or w == r or len(w) > 24 or len(r) > 24:
        return None
    if similarity(w, r) < 0.25:  # 소리가 전혀 다르면 고쳐 말한 게 아니라 다른 부탁
        return None
    return w, r


def learn(wrong_text: str, right_text: str) -> tuple[str, str] | None:
    pair = diff_pair(wrong_text, right_text)
    if not pair:
        return None
    remember_pair(pair)
    return pair


def apply(text: str) -> str:
    """기억해 둔 쌍으로 고침. 낱말 경계에서만 바꿈."""
    out = text
    for p in sorted(load(), key=lambda p: -len(p["wrong"])):
        w = p["wrong"]
        if w in out and p["right"] not in out:
            out = re.sub(r"(?<![가-힣A-Za-z0-9])" + re.escape(w), p["right"], out)
    return out


def hint_words(n: int = 15) -> list[str]:
    words: list[str] = []
    for p in sorted(load(), key=lambda p: -p.get("count", 1)):
        if p["right"] not in words:
            words.append(p["right"])
    return words[:n]


def forget_all() -> None:
    with _lock:
        try:
            _file().unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- 녹음 모으기 (동의했을 때만)
def save_sample(audio: bytes, text: str) -> Path | None:
    if not audio or not text:
        return None
    d = samples_dir()
    d.mkdir(parents=True, exist_ok=True)
    name = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}.wav"
    path = d / name
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(audio)
    meta = d / "metadata.csv"
    new = not meta.exists()
    with _lock, meta.open("a", newline="", encoding="utf-8") as f:
        wr = csv.writer(f)
        if new:
            wr.writerow(["file_name", "transcription"])  # Hugging Face audiofolder 형식
        wr.writerow([name, text])
    return path


def sample_stats() -> tuple[int, float]:
    """(녹음 수, 전체 초)."""
    d = samples_dir()
    n, sec = 0, 0.0
    for f in d.glob("*.wav") if d.exists() else []:
        try:
            with wave.open(str(f)) as w:
                sec += w.getnframes() / float(w.getframerate() or RATE)
            n += 1
        except (OSError, wave.Error, EOFError):
            continue
    return n, sec


def delete_samples() -> None:
    shutil.rmtree(samples_dir(), ignore_errors=True)


def merge(wrong_text: str, fix: str) -> tuple[str, tuple[str, str] | None]:
    """고쳐 말한 게 일부만일 때('아니, 일시정지') 원래 문장의 비슷한 부분만 바꿔서 온전한 부탁을 만듦.
    돌려주는 값: (실행할 문장, (틀린 말, 맞는 말) 또는 None)."""
    a, b = wrong_text.split(), fix.split()
    if not a or not b:
        return fix, None
    if len(b) >= len(a):
        return fix, diff_pair(wrong_text, fix)
    best, score, span = None, 0.4, None
    for size in {len(b), len(b) + 1}:
        for i in range(0, len(a) - size + 1):
            win = " ".join(a[i:i + size])
            s = similarity(win, fix)
            if s > score and win != fix:
                best, score, span = win, s, (i, i + size)
    if not best:
        return fix, None
    new = " ".join(a[:span[0]] + b + a[span[1]:])
    return new, (best, fix)


def remember_pair(pair: tuple[str, str]) -> bool:
    """기억함. 처음 배운 쌍이면 True."""
    w, r = pair
    new = True
    with _lock:
        pairs = load()
        for p in pairs:
            if p["wrong"] == w:
                new = p["right"] != r
                p["right"], p["count"], p["at"] = r, p.get("count", 1) + 1, time.time()
                break
        else:
            pairs.append({"wrong": w, "right": r, "count": 1, "at": time.time()})
        _save(pairs)
    log.info("고쳐 말한 것 기억: %r -> %r", w, r)
    return new
