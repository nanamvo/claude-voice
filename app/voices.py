"""비서 목소리 목록과 '말투' 묶음.

목소리는 edge-tts(마이크로소프트 무료 신경망 목소리, 인터넷 필요)를 씁니다.
- 한국어 목소리: 선희·인준·현수
- 다국어 목소리: 한국어도 읽어 주는 외국 목소리 (억양이 살짝 외국인처럼 들릴 수 있음)
- Supertonic 목소리 10개: PC 안에서 만드는 자연스러운 목소리 (인터넷 없이, 처음 한 번 받아 둔 뒤)
- PC 안 목소리: 윈도우에 깔린 한국어 음성 (인터넷 없이, 품질은 낮음)

실제로 쓸 수 있는 목록은 PC에서 마이크로소프트 목록을 받아 와서 고칩니다(일주일에 한 번).
받지 못하면 아래 기본 목록을 씁니다. 알림 읽기는 이와 상관없이 늘 PC 안에서 만든 목소리입니다
(Supertonic 이 준비됐으면 Supertonic, 아니면 윈도우 목소리).
"""
from __future__ import annotations

import json
import logging
import re
import time

log = logging.getLogger("voices")

LOCAL = "local"   # 윈도우에 깔린 목소리 (인터넷 없이)

_KO_NAMES = {"SunHi": "선희", "InJoon": "인준", "Hyunsu": "현수", "BongJin": "봉진", "GookMin": "국민",
             "JiMin": "지민", "SeoHyeon": "서현", "SoonBok": "순복", "YuJin": "유진"}
_GENDER = {"Female": "여성", "Male": "남성"}
_LANG = {"en-US": "미국", "en-GB": "영국", "en-AU": "호주", "fr-FR": "프랑스", "de-DE": "독일",
         "it-IT": "이탈리아", "pt-BR": "브라질", "es-ES": "스페인", "ja-JP": "일본", "zh-CN": "중국"}

# 받아 온 목록이 없을 때 쓰는 기본 목록 (값, 이름)
BASE = [
    ("ko-KR-SunHiNeural", "선희 · 한국어 여성 (기본)"),
    ("ko-KR-InJoonNeural", "인준 · 한국어 남성"),
    ("ko-KR-HyunsuMultilingualNeural", "현수 · 한국어 남성 (다국어)"),
    ("en-US-AvaMultilingualNeural", "에이바 · 다국어 여성 (미국, 외국인 억양일 수 있어요)"),
    ("en-US-EmmaMultilingualNeural", "엠마 · 다국어 여성 (미국, 외국인 억양일 수 있어요)"),
    ("en-US-AndrewMultilingualNeural", "앤드루 · 다국어 남성 (미국, 외국인 억양일 수 있어요)"),
    ("en-US-BrianMultilingualNeural", "브라이언 · 다국어 남성 (미국, 외국인 억양일 수 있어요)"),
    ("fr-FR-VivienneMultilingualNeural", "비비엔 · 다국어 여성 (프랑스, 외국인 억양일 수 있어요)"),
    ("fr-FR-RemyMultilingualNeural", "레미 · 다국어 남성 (프랑스, 외국인 억양일 수 있어요)"),
    ("de-DE-SeraphinaMultilingualNeural", "세라피나 · 다국어 여성 (독일, 외국인 억양일 수 있어요)"),
    ("de-DE-FlorianMultilingualNeural", "플로리안 · 다국어 남성 (독일, 외국인 억양일 수 있어요)"),
    (LOCAL, "PC 안 목소리 (인터넷 없이, 소리는 덜 자연스러워요)"),
]

SUPERTONIC = [(f"supertonic:{n}", f"슈퍼토닉 {'여성' if n[0] == 'F' else '남성'} {n[1]} · PC 안 (인터넷 없이)")
              for n in ["F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5"]]

# 말투 묶음: (이름, 목소리, 빠르기 %, 높낮이 Hz)
PRESETS = [
    ("기본 비서", "ko-KR-SunHiNeural", 10, 0),
    ("프라이데이 · 밝고 경쾌하게", "ko-KR-SunHiNeural", 12, 4),
    ("차분한 아나운서", "ko-KR-SunHiNeural", -4, -1),
    ("자비스 · 차분한 집사", "ko-KR-InJoonNeural", 2, -3),
    ("울트론 · 낮고 묵직하게", "ko-KR-HyunsuMultilingualNeural", -5, -8),
    ("빠른 요약 모드", "ko-KR-InJoonNeural", 20, 0),
    ("외국인 비서 앤드루", "en-US-AndrewMultilingualNeural", 5, 0),
    ("슈퍼토닉 · PC 안 여성 (인터넷 없이)", "supertonic:F1", 5, 0),
    ("슈퍼토닉 · PC 안 남성 (인터넷 없이)", "supertonic:M1", 5, 0),
]

RATE_RANGE = (-30, 60)    # %
PITCH_RANGE = (-20, 20)   # Hz
_CACHE_DAYS = 7


def rate_str(v) -> str:
    v = int(round(float(v)))
    v = max(RATE_RANGE[0], min(RATE_RANGE[1], v))
    return f"{v:+d}%"


def pitch_str(v) -> str:
    v = int(round(float(v)))
    v = max(PITCH_RANGE[0], min(PITCH_RANGE[1], v))
    return f"{v:+d}Hz"


def parse_rate(s, default: int = 10) -> int:
    m = re.match(r"^\s*([+-]?\d+)\s*%?\s*$", str(s or ""))
    return int(m.group(1)) if m else default


def parse_pitch(s, default: int = 0) -> int:
    m = re.match(r"^\s*([+-]?\d+)\s*(hz)?\s*$", str(s or ""), re.I)
    return int(m.group(1)) if m else default


def label_for(v: dict) -> str | None:
    """마이크로소프트 목록의 한 줄 -> 보기 좋은 이름. 한국어도 못 읽는 목소리면 None."""
    short = str(v.get("ShortName", ""))
    loc = str(v.get("Locale", ""))
    gender = _GENDER.get(str(v.get("Gender", "")), "")
    m = re.match(r"^[a-z]{2}-[A-Z]{2}-([A-Za-z]+?)(Multilingual)?Neural$", short)
    if not m:
        return None
    name, multi = m.group(1), bool(m.group(2))
    if loc.startswith("ko-"):
        ko = _KO_NAMES.get(name, name)
        return f"{ko} · 한국어 {gender}" + (" (다국어)" if multi else "")
    if not multi:
        return None
    where = _LANG.get(loc, loc)
    return f"{name} · 다국어 {gender} ({where}, 외국인 억양일 수 있어요)"


def from_edge_list(items: list[dict]) -> list[tuple[str, str]]:
    ko, multi = [], []
    for v in items or []:
        lab = label_for(v)
        if not lab:
            continue
        (ko if str(v.get("Locale", "")).startswith("ko-") else multi).append((v["ShortName"], lab))
    order = {"ko-KR-SunHiNeural": 0, "ko-KR-InJoonNeural": 1, "ko-KR-HyunsuMultilingualNeural": 2}
    ko.sort(key=lambda p: (order.get(p[0], 9), p[1]))
    multi.sort(key=lambda p: (not p[0].startswith("en-US"), p[1]))
    if ko:
        ko[0] = (ko[0][0], ko[0][1] + (" (기본)" if ko[0][0] == "ko-KR-SunHiNeural" else ""))
    return ko + multi


def name_of(v: str | None) -> str:
    """목소리 값 -> 짧은 이름 (예: '선희', '슈퍼토닉 남성 1', 'PC 안 목소리')."""
    v = str(v or "")
    if v == LOCAL:
        return "PC 안"
    for val, lab in all_voices():
        if val == v:
            return re.sub(r"\s*\(.*\)$", "", lab.split(" · ")[0]).strip()
    m = re.match(r"^[a-z]{2}-[A-Z]{2}-([A-Za-z]+?)(Multilingual)?Neural$", v)
    if m:
        return _KO_NAMES.get(m.group(1), m.group(1))
    return v or "기본"


def _cache_path():
    from config import data_dir
    return data_dir() / "voices.json"


def cached() -> list[tuple[str, str]] | None:
    try:
        d = json.loads(_cache_path().read_text(encoding="utf-8"))
        pairs = [tuple(p) for p in d.get("voices", []) if isinstance(p, list) and len(p) == 2]
        return pairs or None
    except Exception:  # noqa: BLE001
        return None


def all_voices() -> list[tuple[str, str]]:
    """설정창에 보여 줄 목록 (받아 둔 목록이 있으면 그것, 없으면 기본 목록).
    그다음 Supertonic 10개, 맨 끝은 윈도우 목소리."""
    got = cached()
    pairs = list(got) if got else [p for p in BASE if p[0] != LOCAL]
    return pairs + SUPERTONIC + [p for p in BASE if p[0] == LOCAL]


def refresh(force: bool = False) -> list[tuple[str, str]] | None:
    """마이크로소프트에서 목소리 목록을 받아 와서 저장 (일주일에 한 번). 실패하면 None."""
    path = _cache_path()
    try:
        if not force and path.exists() and time.time() - path.stat().st_mtime < _CACHE_DAYS * 86400:
            return cached()
    except OSError:
        pass
    try:
        import asyncio

        import edge_tts
        items = asyncio.run(edge_tts.list_voices())
        pairs = from_edge_list(items)
        if not pairs:
            return None
        path.write_text(json.dumps({"at": time.time(), "voices": pairs}, ensure_ascii=False), encoding="utf-8")
        log.info("목소리 목록 받음: %d개", len(pairs))
        return pairs
    except Exception as e:  # noqa: BLE001
        log.info("목소리 목록을 받지 못해 기본 목록을 써요: %s", e)
        return None
