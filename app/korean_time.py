"""'5분 뒤에 알려줘', '오후 3시 반에 회의 알림 맞춰줘' 같은 말에서 시간 뽑기."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

_SINO = {"영": 0, "공": 0, "일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "륙": 6,
         "칠": 7, "팔": 8, "구": 9}
_NATIVE_TENS = {"열": 10, "스물": 20, "스무": 20, "서른": 30, "마흔": 40, "쉰": 50}
_NATIVE_ONES = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "석": 3, "네": 4, "넷": 4,
                "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9}


def korean_number(word: str) -> int | None:
    """'25', '이십오', '스물다섯', '열두', '삼십' -> 숫자. 모르면 None."""
    w = word.strip()
    if not w:
        return None
    if w.isdigit():
        return int(w)
    # 고유어: 스물다섯, 열두, 서른
    for tens_word, tens in sorted(_NATIVE_TENS.items(), key=lambda kv: -len(kv[0])):
        if w.startswith(tens_word):
            rest = w[len(tens_word):]
            if not rest:
                return tens
            if rest in _NATIVE_ONES:
                return tens + _NATIVE_ONES[rest]
            return None
    if w in _NATIVE_ONES:
        return _NATIVE_ONES[w]
    # 한자어: 이십오, 백, 십, 삼십
    total, cur = 0, 0
    for ch in w:
        if ch in _SINO:
            cur = _SINO[ch]
        elif ch == "십":
            total += (cur or 1) * 10
            cur = 0
        elif ch == "백":
            total += (cur or 1) * 100
            cur = 0
        else:
            return None
    return total + cur


_NUMWORD = "영공일이삼사오육륙칠팔구십백한두세네다섯여섯일곱여덟아홉열스물스무서른마흔쉰하나둘셋넷석"
_UNIT_RE = re.compile(rf"([{_NUMWORD}]+)\s*(시간|시|분|초)")


def digits_in(text: str) -> str:
    """'세 시 반' -> '3 시 반', '이십 분' -> '20 분'."""
    def repl(m):
        n = korean_number(m.group(1))
        if n is None:
            # 앞 글자가 숫자가 아닌 단어의 일부일 수 있음 (예: '알림이 십분') -> 뒤쪽부터 다시 시도
            word = m.group(1)
            for k in range(1, len(word)):
                n = korean_number(word[k:])
                if n is not None:
                    return word[:k] + f"{n} {m.group(2)}"
            return m.group(0)
        return f"{n} {m.group(2)}"
    return _UNIT_RE.sub(repl, text)


@dataclass
class ParsedReminder:
    due: datetime
    label: str
    kind: str  # "timer" | "reminder"


_REL_RE = re.compile(
    r"(?:(\d+)\s*시간)?\s*(?:(\d+)\s*분)?\s*(?:(\d+)\s*초)?\s*(반)?\s*(?:뒤|후|있다가|이따가|지나서|지나면)")
_TIMER_RE = re.compile(r"(?:(\d+)\s*시간)?\s*(?:(\d+)\s*분)?\s*(?:(\d+)\s*초)?\s*(?:짜리\s*)?타이머")
_TIMER_RE2 = re.compile(r"타이머\s*(?:(\d+)\s*시간)?\s*(?:(\d+)\s*분)?\s*(?:(\d+)\s*초)?")
_ABS_RE = re.compile(
    r"(오늘|내일|모레)?\s*(오전|오후|아침|낮|저녁|밤|새벽)?\s*(\d{1,2})\s*(?:시|:)\s*(?:(\d{1,2})\s*분?|(반))?\s*(?:에|쯤|까지|정각)?")

_REQUEST_WORDS = [
    "알림 맞춰 줘", "알림 맞춰줘", "알림 설정해 줘", "알림 설정해줘", "알림 해 줘", "알림 해줘", "알림 줘",
    "알람 맞춰 줘", "알람 맞춰줘", "알람 해줘", "타이머 맞춰 줘", "타이머 맞춰줘", "타이머 해줘", "타이머 설정해줘",
    "리마인드 해줘", "알려 줘", "알려줘", "알려주세요", "깨워 줘", "깨워줘", "말해 줘", "말해줘", "얘기해줘",
    "알림", "알람", "타이머", "맞춰줘", "맞춰 줘", "라고", "이라고", "하라고",
]


def _clean_label(text: str) -> str:
    t = text
    for w in _REQUEST_WORDS:
        t = t.replace(w, " ")
    t = re.sub(r"^(에|에는|쯤|후에|뒤에)\s+", "", t.strip())
    t = re.sub(r"\s+(에|좀|좀요)$", "", t.strip())
    if re.fullmatch(r"(에|에는|쯤|후에|뒤에|좀)", t.strip()):
        t = ""
    t = re.sub(r"\s+", " ", t).strip(" ,.")
    return t


def parse_reminder(text: str, now: datetime | None = None) -> ParsedReminder | None:
    now = now or datetime.now()
    t = digits_in(text)

    # 1) 타이머: "10분 타이머", "타이머 3분"
    for rx in (_TIMER_RE, _TIMER_RE2):
        m = rx.search(t)
        if m and any(m.group(i) for i in (1, 2, 3)):
            h, mi, s = (int(m.group(i) or 0) for i in (1, 2, 3))
            due = now + timedelta(hours=h, minutes=mi, seconds=s)
            label = _clean_label(t[: m.start()] + " " + t[m.end():])
            return ParsedReminder(due, label or "타이머", "timer")

    # 2) 상대 시간: "5분 뒤에", "1시간 반 후에"
    m = _REL_RE.search(t)
    if m and any(m.group(i) for i in (1, 2, 3)):
        h, mi, s = (int(m.group(i) or 0) for i in (1, 2, 3))
        if m.group(4):  # '반'
            if m.group(1) and not m.group(2):
                mi += 30
            elif m.group(2) and not m.group(1):
                s += 30
        due = now + timedelta(hours=h, minutes=mi, seconds=s)
        label = _clean_label(t[: m.start()] + " " + t[m.end():])
        return ParsedReminder(due, label or "알림", "reminder")

    # 3) 절대 시간: "오후 3시 반에", "내일 아침 9시", "15:30"
    m = _ABS_RE.search(t)
    if m:
        day, ampm, hh = m.group(1), m.group(2), int(m.group(3))
        mm = 30 if m.group(5) else int(m.group(4) or 0)
        if hh > 24 or mm > 59:
            return None
        if ampm in ("오후", "저녁", "밤") and hh < 12:
            hh += 12
        elif ampm == "낮" and hh < 7:
            hh += 12
        elif ampm in ("오전", "새벽", "아침") and hh == 12:
            hh = 0
        hh %= 24
        if not ampm and (2 if not day else 1) <= hh <= 6:
            hh += 12        # '3시에 회의' 는 거의 늘 오후 (새벽이면 '새벽 3시'라고 말함). 밤 1시는 흔해서 그대로
        base = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if day in ("내일", "모레"):
            base += timedelta(days=1 if day == "내일" else 2)
            due = base
        elif day == "오늘" or ampm:
            due = base if base > now else base + timedelta(days=1)
        else:
            # 오전/오후 말이 없으면 가장 가까운 앞으로의 시각
            options = [base, base + timedelta(hours=12)] if hh < 12 else [base]
            options += [o + timedelta(days=1) for o in options]
            due = min(o for o in options if o > now)
        label = _clean_label(t[: m.start()] + " " + t[m.end():])
        return ParsedReminder(due, label or "알림", "reminder")
    return None


def say_time(dt: datetime, now: datetime | None = None) -> str:
    """알림 시각을 말로: '오후 3시 30분', '내일 오전 9시'."""
    now = now or datetime.now()
    day = ""
    if dt.date() == (now + timedelta(days=1)).date():
        day = "내일 "
    elif dt.date() == (now + timedelta(days=2)).date():
        day = "모레 "
    elif dt.date() != now.date():
        day = f"{dt.month}월 {dt.day}일 "
    ampm = "오전" if dt.hour < 12 else "오후"
    h = dt.hour % 12 or 12
    m = f" {dt.minute}분" if dt.minute else ""
    return f"{day}{ampm} {h}시{m}"


def say_duration(delta: timedelta) -> str:
    total = int(round(delta.total_seconds()))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h}시간")
    if m:
        parts.append(f"{m}분")
    if s and not h:
        parts.append(f"{s}초")
    return " ".join(parts) or "곧"
