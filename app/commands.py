"""말을 명령으로 바꾸는 부분 (규칙 기반, 인터넷 없이 바로 동작).

여기서 못 알아들은 말은 Claude 에게 넘어갑니다.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from colloquial import normalize_colloquial
from dataclasses import dataclass, field

from korean_time import korean_number, parse_reminder
from text_utils import normalize, similarity


@dataclass
class Intent:
    kind: str
    params: dict = field(default_factory=dict)


_OPEN_VERBS = ["켜 주세요", "켜주세요", "켜 줘", "켜줘", "켜 봐", "켜봐", "켜", "열어 줘", "열어줘", "열어 봐",
               "열어봐", "열어", "실행해 줘", "실행해줘", "실행시켜 줘", "실행시켜줘", "실행해", "실행",
               "띄워 줘", "띄워줘", "틀어 줘", "틀어줘", "틀어", "시작해 줘", "시작해줘", "들어가 줘", "들어가줘", "들어가 봐", "들어가봐", "들어가", "접속해 줘", "접속해줘", "접속해",
               "보여 줘", "보여줘", "켜 줄래", "켜줄래", "열어 줄래", "열어줄래",
               # 받아쓰기가 끝을 잘라 먹거나 바꿔 적은 경우 ('더지랜드 틀어서', '마크 켜서')
               "틀어서", "켜서", "열어서", "실행해서", "실행시켜", "틀어 주세요", "틀어주세요", "열어 주세요",
               "열어주세요", "실행해 주세요", "실행해주세요", "틀어 줄래", "틀어줄래", "틀어 봐", "틀어봐"]
# '내일 회의 몇 시야', '약속 몇 시였지' — 지금 시각이 아니라 일정을 묻는 말
_PLAN_TIME = re.compile(r"(일정|약속|스케줄|회의|미팅|수업|예약|출발|도착|퇴근|출근|점심|저녁|모임|면접|시험|경기|"
                        r"내일|모레|글피|어제|다음\s*주|이번\s*주|주말|[월화수목금토일]요일|시작|끝나|마감|비행기|기차|버스)")
_PLAY_TAIL = re.compile(r"(틀어|재생해|재생|플레이해)\s*(줘|줄래|봐|주세요|서)?\s*$")


def play_ask(text: str) -> bool:
    """'○○ 틀어줘' / '○○ 재생해' — 무언가를 틀라는 말인지 (게임·앱을 켜라는 '켜/열어'와 구별)."""
    return bool(_PLAY_TAIL.search((text or "").strip(" ?.!")))


_FILLER = ["좀", "한번", "한 번", "빨리", "지금", "얼른", "나", "그", "저기"]


def _strip_verbs(text: str, verbs: list[str]) -> tuple[str, bool]:
    t = text.strip()
    for v in sorted(verbs, key=len, reverse=True):
        if t.endswith(v):
            return t[: -len(v)].strip(), True
    return t, False


def _strip_filler(text: str) -> str:
    words = [w for w in text.split(" ") if w and w not in _FILLER]
    t = " ".join(words)
    t = re.sub(r"(을|를|좀)$", "", t).strip()
    return t


def _has(text: str, *words: str) -> bool:
    return any(w in text for w in words)


def match_learned(text: str, learned: list[dict]) -> dict | None:
    """배운 명령 중 말과 맞는 것을 찾습니다."""
    n = normalize(text).replace(" ", "")
    if not n:
        return None
    best = None
    for cmd in learned:
        for trig in cmd.get("triggers", []):
            tn = normalize(trig).replace(" ", "")
            if not tn:
                continue
            if tn == n or (len(tn) >= 3 and tn in n):
                score = 1.0
            else:
                score = similarity(tn, n)
            if score >= 0.85 and (best is None or score > best[0]):
                best = (score, cmd)
    return best[1] if best else None


def _split_message(t: str, channel_re: str) -> tuple[str | None, str]:
    """'민수한테 카톡으로 오늘 늦는다고 보내줘' -> ('민수', '오늘 늦는다고')."""
    t = re.sub(channel_re, " ", t)
    to = None
    m = re.search(r"(\S+?)\s*(?:한테|에게|께|님께|님한테)(?:\s|$)", t)
    if m:
        to = re.sub(r"님$", "", m.group(1)) or None
        t = t[:m.start()] + " " + t[m.end():]
    t = re.sub(r"\s*(보내 ?줘|보내 ?줄래|보내 ?봐|보내 ?주세요|보내|전해 ?줘|전해|남겨 ?줘|남겨|"
               r"써 ?줘|써 ?줄래|써 ?주세요|써|작성해 ?줘|작성해|작성|답장해 ?줘|답장)\s*", " ", t)
    topic = re.sub(r"\s+", " ", t).strip()
    topic = re.sub(r"^(좀|하나)\s*|\s*(좀|하나)$", "", topic).strip()
    return to, topic


_CANCEL_ALL = re.compile(r"전부|모두|모든|전체|싹\s*다|다\s*(취소|지워|삭제|꺼|없애)|있는\s*거\s*다")


def cancel_target(t: str) -> dict:
    """'알람 다 지워' -> 전부, '다섯 시 알람 지워' -> 그 시각 것만, '라면 타이머 꺼' -> 그 이름 것만.

    '다섯'의 '다'를 '전부'로 잘못 읽어 알림을 다 지우던 일을 막습니다."""
    if _CANCEL_ALL.search(t):
        return {"all": True}
    rest = re.sub(r"(알림|알람|타이머|리마인드)", " ", t)
    rest = re.sub(r"(취소|지워|삭제|꺼|없애)(\s*(해|줘|줄래|주세요|버려|봐))*", " ", rest)
    rest = re.sub(r"(에|은|는|을|를|이|가|도|좀|그|이|저|거|것|맞춘|맞춰\s*둔|맞춰\s*놓은|해\s*둔|방금|아까|마지막)(?=\s|$)", " ", rest)
    rest = re.sub(r"\s+", " ", rest).strip()
    if not rest:
        return {"all": False}
    if re.search(r"\d|시|반", rest) and re.search(r"(\d|[한두세네다여일아열])\S*\s*시", rest):
        when = parse_reminder(rest + " 알람")
        if when:
            return {"all": False, "at": f"{when.due.hour:02d}:{when.due.minute:02d}", "say": rest}
    span = _day_span(rest)
    if span:
        return {"all": False, "span": span, "say": rest}
    if len(rest) <= 12 and not re.search(r"\d|분|초", rest):
        return {"all": False, "label": rest, "say": rest}
    return {"all": False}


_PARTS = {"새벽": (0, 6), "아침": (5, 11), "오전": (0, 12), "점심": (11, 14), "오후": (12, 24), "저녁": (17, 22), "밤": (19, 24)}


def _day_span(rest: str):
    """'내일 아침' -> 내일 5시~11시 (ISO 시작, 끝). 날·때 말만 있을 때."""
    words = rest.split()
    if not words or any(w not in ("오늘", "내일", "낼", "모레", *_PARTS) for w in words):
        return None
    day = 1 if ("내일" in words or "낼" in words) else 2 if "모레" in words else 0
    a, b = next((_PARTS[w] for w in words if w in _PARTS), (0, 24))
    base = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=day)
    return [(base + timedelta(hours=a)).isoformat(timespec="seconds"), (base + timedelta(hours=b)).isoformat(timespec="seconds")]


_PAUSE_WORDS = {"일시정지", "멈춰", "멈추", "멈춤", "정지", "스톱", "스탑", "중지", "pause", "잠깐멈춰", "잠시멈춰"}
_PLAY_WORDS = {"재생", "다시틀어", "계속틀어", "이어서틀어", "다시재생", "계속재생", "이어서재생", "다시켜", "플레이",
               "이어서봐", "다시봐", "다시시작"}
_MEDIA_CONTEXT = r"(유튜브|유투브|youtube|동영상|영상|노래|음악|뮤직|플레이어|화면|지금|그거|이거|잠깐|잠시|좀|에서|것|거)"


def media_control(t: str) -> str | None:
    """'유튜브 일시정지해줘', '유튜브 1시정지', '잠깐 일수장시 해줘' -> 'play_pause' (검색보다 먼저).

    받아쓰기가 '일시'를 '1시'로, '일시정지'를 '일수장시'처럼 적어도 알아듣습니다.
    재생/일시정지는 윈도우 미디어 키 하나(누를 때마다 바뀜)로 합니다."""
    from text_utils import similarity
    if re.search(r"(검색|찾아|보여 ?줘|알려|방법|하는 ?법)", t):
        return None
    s = re.sub(r"1\s*시\s*(정지|중지|정시|증지)", "일시정지", t)
    s = re.sub(r"일\s*시\s*(정지|중지)", "일시정지", s)
    s = re.sub(r"(다음|이전)", r" \1", s)
    s = re.sub(_MEDIA_CONTEXT, " ", s)
    s = re.sub(r"(으로|로|을|를|은|는|이|가|도)(?=\s|$)", " ", s)
    for _ in range(3):
        s = re.sub(r"\s*(시켜 ?줘|시켜|해 ?줘|해 ?줄래|해 ?봐|해 ?주세요|해|줘|줄래|주세요|봐|요)\s*$", "", s.strip())
    toks = [w for w in s.split() if w]
    if not toks:
        return None
    joined = "".join(toks)
    # '1시정지에 따라 1시정지'처럼 받아쓰기가 덧붙인 말이 있어도 '일시정지'가 그대로 들어 있으면
    if len(joined) <= 16 and ("일시정지" in joined or "다시재생" in joined):
        return "play_pause"
    if joined in _PAUSE_WORDS or joined in _PLAY_WORDS:
        return "play_pause"
    if joined in ("다음", "다음곡", "다음꺼", "다음거", "넘겨"):
        return "next"
    if joined in ("이전", "이전곡", "전곡", "이전꺼", "이전거", "앞에꺼", "앞에거"):
        return "prev"
    # 소리가 비슷한 받아쓰기 실수 ('일수장시', '일시중지', '1시정지') - 짧은 말일 때만
    if len(joined) <= 9 and len(toks) <= 2:
        for w in toks:
            if 3 <= len(w) <= 5 and similarity(w, "일시정지") >= 0.7:
                return "play_pause"
    return None


def _image_query(q: str) -> str:
    q = re.sub(r"^(클로드|저기|그|혹시)\s+", "", q.strip())
    q = re.sub(r"\s*(좀|를|을)$", "", q).strip()
    q = re.sub(r"(?<=\S)(은|는)$", "", q).strip() if len(q) > 2 else q
    return "" if q in ("", "이거", "그거", "저거", "너", "나", "내") else q


_LIVE = (r"(날씨|기온|온도|몇\s*도|미세\s*먼지|비\s*(와|오|올|온대)|눈\s*(와|오|올)|우산|주가|주식|코스피|코스닥|나스닥|환율|달러|엔화|"
         r"비트\s*코인|코인|이더리움|시세|금값|유가|기름값|경기\s*(결과|어떻게|언제|일정|몇\s*시|오늘|있어|해\?)|중계|스코어|몇\s*대\s*몇|이겼|졌어|골\s*넣|"
         r"뉴스|속보|소식|발표|개봉|순위|랭킹|1위|실검|트렌드|출시|공개|로또|당첨\s*번호)")
_ASK = r"(어때|어떄|얼마|몇|뭐야|뭐|있어|했어|넣었|이겼|졌|나왔|됐|되나|될까|와\?|오나|올까|알려|궁금|맞아|인가|이야|야\??$|\?$)"


_MY_GAME = re.compile(r"(판|게임|겜|랭겜|롤|트롤|팀원|나\s|내가|우리가|또\s*졌|오늘도)")


def is_live_question(t: str) -> bool:
    """지금·오늘 기준으로 답이 바뀌는 질문인지 (AI 혼자서는 모르는 것)."""
    m = re.search(_LIVE, t)
    if not m:
        return False
    if re.fullmatch(r"이겼|졌어", m.group(0)) and not re.search(_LIVE, t[:m.start()] + t[m.end():]):
        # '트롤 만나서 졌어', '나 또 졌어' 는 내 얘기. '토트넘 졌어?' 처럼 묻는 말만 찾아봄
        if _MY_GAME.search(t):
            return False
    if re.search(r"(켜|열어|틀어|재생|보여 ?줘|찾아 ?줘|검색)", t) and not re.search(r"(알려|어때|얼마)", t):
        return False
    return bool(re.search(_ASK, t)) or bool(re.search(r"(오늘|어제|내일|지금|요즘|최근|이번 ?주|올해)", t)) or \
        bool(re.search(r"(주가|시세|환율|날씨|뉴스|결과|당첨\s*번호|로또\s*번호|순위|스코어)$", t))



# ---- 한 번에 두 가지 시키기 ("크롬 열고 네이버 들어가", "볼륨 줄이고 유튜브 멈춰")
_STEM = {"켜": "켜", "열": "열어", "열어": "열어", "끄": "꺼", "꺼": "꺼", "줄이": "줄여", "올리": "올려",
         "낮추": "낮춰", "높이": "높여", "멈추": "멈춰", "닫": "닫아", "닫아": "닫아", "틀": "틀어", "틀어": "틀어",
         "들어가": "들어가", "찾": "찾아", "찾아": "찾아", "검색하": "검색해", "검색해": "검색해", "하": "해", "해": "해",
         "띄우": "띄워", "띄워": "띄워", "재생하": "재생해", "실행하": "실행해", "실행해": "실행해",
         "최소화하": "최소화해", "정지하": "정지해", "음소거하": "음소거해", "알려 주": "알려 줘", "보여 주": "보여 줘"}



_KD = {"영": 0, "공": 0, "일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}
_KU = {"십": 10, "백": 100, "천": 1000}


def ko_num(w: str) -> float | None:
    """'12', '3.5', '삼십오', '백이십', '이만' -> 숫자. 못 읽으면 None."""
    w = w.replace(",", "").strip()
    if re.fullmatch(r"\d+(\.\d+)?", w):
        return float(w)
    if not w or not re.fullmatch(r"[영공일이삼사오육칠팔구십백천만]+", w):
        return None
    total, part, digit = 0, 0, 0
    for ch in w:
        if ch in _KD:
            digit = _KD[ch]
        elif ch in _KU:
            part += (digit or 1) * _KU[ch]
            digit = 0
        elif ch == "만":
            total += ((part + digit) or 1) * 10000
            part, digit = 0, 0
    return float(total + part + digit)


_OPS = {"더하기": "+", "플러스": "+", "빼기": "-", "마이너스": "-", "곱하기": "*", "곱": "*", "나누기": "/", "나누면": "/",
        "+": "+", "-": "-", "x": "*", "*": "*", "×": "*", "/": "/", "÷": "/"}


def _num_won(w: str) -> float | None:
    w = re.sub(r"(원|개|명|킬로|키로)$", "", w.replace(",", "").strip())
    m = re.fullmatch(r"(\d+(?:\.\d+)?|[일이삼사오육칠팔구십백천]+)?\s*(만|천|백)?", w)
    if not m or not (m.group(1) or m.group(2)):
        return None
    base = ko_num(m.group(1)) if m.group(1) else 1.0
    if base is None:
        return None
    return base * {"만": 10000, "천": 1000, "백": 100, None: 1}[m.group(2)]


def _fmt(v: float) -> str:
    return f"{int(round(v)):,}" if abs(v - round(v)) < 1e-9 else f"{v:,.2f}".rstrip("0").rstrip(".")


def percent(t: str) -> str | None:
    """'3만원의 15%', '5만원에서 20% 할인하면', '200의 30퍼센트' 를 바로 계산."""
    m = re.search(r"([\d,.일이삼사오육칠팔구십백천만]+\s*원?)\s*(의|에서)\s*(\d+(?:\.\d+)?)\s*(%|퍼센트|프로)\s*(할인|빼|깎|올리|더하|추가)?", t)
    if not m:
        return None
    base = _num_won(m.group(1).replace(" ", ""))
    if base is None:
        return None
    r = float(m.group(3)) / 100
    unit = "원" if "원" in m.group(1) else ""
    if m.group(5) in ("할인", "빼", "깎"):
        v = base * (1 - r)
        return f"{_fmt(v)}{unit}이에요. {_fmt(base * r)}{unit} 할인돼요."
    if m.group(5) in ("올리", "더하", "추가"):
        return f"{_fmt(base * (1 + r))}{unit}이에요."
    out = _fmt(base * r)
    if unit:
        return f"{out}{unit}이에요."
    return f"{out}{'예요' if out[-1] in '2459' else '이에요'}."


def calc(t: str) -> str | None:
    """간단한 사칙연산이면 답(문장), 아니면 None. AI 를 거치지 않으니 바로 대답합니다."""
    t = re.sub(r"(은|는|이|가)?\s*(얼마|몇)(야|예요|에요|이야|지|냐|인지)?\s*(알려\s*줘|계산해\s*줘|계산해)?\s*\??$", "", t.strip(" ?"))
    t = re.sub(r"\s*(계산해\s*줘|계산해|하면)\s*$", "", t)
    t = re.sub(r"(?<=\S)(은|는|을|를|면)$", "", t)
    t = re.sub(r"(?<=\d)(이|가)$", "", t)
    t = re.sub(r"(\d)([+\-*/×÷x])(\d)", r"\1 \2 \3", t)
    words = t.split()
    if len(words) < 3 or len(words) > 9 or len(words) % 2 == 0:
        return None
    nums, ops = [], []
    for i, w in enumerate(words):
        if i % 2 == 0:
            w = re.sub(r"(에서|에|을|를|으로|로|과|와)$", "", w)
            n = ko_num(w)
            if n is None:
                return None
            nums.append(n)
        else:
            if w not in _OPS:
                return None
            ops.append(_OPS[w])
    expr = " ".join(f"{n!r}" + (f" {ops[i]}" if i < len(ops) else "") for i, n in enumerate(nums))
    try:
        v = eval(expr, {"__builtins__": {}}, {})  # 숫자와 + - * / 만 들어 있음
    except ZeroDivisionError:
        return "0으로는 나눌 수 없어요."
    if abs(v - round(v)) < 1e-9:
        out = f"{int(round(v)):,}"
    else:
        out = f"{v:,.4f}".rstrip("0").rstrip(".")
    last = out.replace(",", "")[-1]
    return f"{out}{'예요' if last in '2459' else '이에요'}."


_WD = "월화수목금토일"


def date_answer(t: str, now=None) -> str | None:
    """'크리스마스까지 며칠 남았어', '다음 주 금요일 며칠이야', '3월 1일 무슨 요일이야' 를 바로 계산합니다."""
    import datetime as _dt
    now = now or _dt.datetime.now()
    today = now.date()
    if not re.search(r"(며칠\s*(이야|이지|이에요|이냐|인지|야|남았|$)|몇\s*일\s*(이야|남았)|무슨\s*요일|몇\s*요일|디데이|d ?데이|까지\s*며칠)", t):
        return None
    target, name = None, ""
    m = re.search(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", t)
    if m:
        try:
            target = _dt.date(today.year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
        name = f"{int(m.group(1))}월 {int(m.group(2))}일"
        if target < today and re.search(r"(남았|까지|디데이)", t):
            target = target.replace(year=today.year + 1)
    elif "크리스마스" in t:
        target, name = _dt.date(today.year, 12, 25), "크리스마스"
        if target < today:
            target = target.replace(year=today.year + 1)
    elif re.search(r"(새해|신정|연말)", t):
        target, name = _dt.date(today.year + 1, 1, 1), "새해"
    else:
        m = re.search(r"(이번\s*주|다음\s*주|다다음\s*주|저번\s*주|지난\s*주)?\s*([월화수목금토일])요일", t)
        if m and m.group(1):
            off = {"이번": 0, "다음": 7, "다다음": 14, "저번": -7, "지난": -7}[re.sub(r"\s*주", "", m.group(1))]
            monday = today - _dt.timedelta(days=today.weekday())
            target = monday + _dt.timedelta(days=off + _WD.index(m.group(2)))
            name = f"{m.group(1)} {m.group(2)}요일"
        else:
            for w, d in (("모레", 2), ("내일", 1), ("어제", -1), ("그저께", -2), ("글피", 3)):
                if w in t:
                    target, name = today + _dt.timedelta(days=d), w
                    break
            m2 = re.search(r"(\d+)\s*일\s*(뒤|후)", t)
            if m2 and not target:
                target, name = today + _dt.timedelta(days=int(m2.group(1))), f"{m2.group(1)}일 뒤"
    if not target:
        return None
    if re.fullmatch(r"\d+월 \d+일", name) and target < today and not re.search(r"(지났|였|었)", t):
        target = target.replace(year=today.year + 1)
    wd = _WD[target.weekday()]
    days = (target - today).days

    def eun(w: str) -> str:
        c = w[-1]
        if "가" <= c <= "힣":
            return w + ("은" if (ord(c) - 0xAC00) % 28 else "는")
        return w + "은"
    if "요일" in name:
        what = f"{target.month}월 {target.day}일이에요."
    elif re.fullmatch(r"\d+월 \d+일", name):
        what = f"{wd}요일이에요."
    else:
        what = f"{target.month}월 {target.day}일 {wd}요일이에요."
    if re.search(r"(남았|까지|디데이|d ?데이)", t):
        if days == 0:
            return f"{eun(name)} 오늘이에요."
        if days < 0:
            return f"{eun(name)} {-days}일 지났어요."
        return f"{name}까지 {days}일 남았어요. {target.month}월 {target.day}일 {wd}요일이에요."
    return f"{eun(name)} {what}"


def split_compound(t: str) -> list[tuple[str, str]]:
    """'A 하고 B' 를 나눌 수 있는 후보들 [(A 명령형, B)]."""
    out = []
    for m in re.finditer(r"(고\s*나서|고서|고|어서|아서|서|그리고)\s+", t):
        left, right = t[: m.start()].strip(), t[m.end():].strip()
        if not left or len(right) < 2:
            continue
        word = re.sub(r"\s", "", m.group(1))
        if word == "그리고":
            out.append((left, right))
            continue
        if word in ("어서", "아서"):
            out.append((left + word[0], right))
        for k in sorted(_STEM, key=len, reverse=True):
            if left.endswith(k):
                out.append((left[: len(left) - len(k)] + _STEM[k], right))
                break
    return out


MULTI_OK = {"open_app", "open_site", "close_app", "volume", "media", "youtube", "search", "type_text", "hotkey",
            "window", "switch_window", "yt_key", "yt_speed", "time", "weather", "reminder", "find_file", "open_folder"}


_LEAD = re.compile(r"^(?:(?:헤이\s*)?(?:클로드|클라우드|크로드)(?:야|아)?|어+|아+|음+|응|야|저기요?|혹시|그+|저)[\s,.~]+")
_TAIL = re.compile(r"[\s,]+(?:빨리|좀|지금|얼른|제발|부탁해(?:요)?|부탁할게(?:요)?|당장|어서|ㅋ+)[\s?!.~]*$")
_STEMS = r"(해|켜|커|꺼|거|열어|닫아|틀어|줄여|줄려|올려|낮춰|높여|멈춰|알려|알랴|넘겨|돌려|띄워|보여|찾아|읽어|적어|기억해)"
_ENDS = re.compile(_STEMS + r"\s*(?:줘요|주라|줄래요?|주세요|주실래요?|주시겠어요|줄\s*수\s*있어(?:요)?|주면\s*돼|죠|좀|봐요?|볼래|봐줘)\s*[?!.~]*$")
_SPELL = [(re.compile(r"(?<=\S)\s+커(줘|봐)"), r" 켜\1"), (re.compile(r"(?<=\S)\s+거(줘|봐)"), r" 꺼\1"),
          (re.compile(r"줄려"), "줄여"), (re.compile(r"보륨|볼룸"), "볼륨"), (re.compile(r"알랴"), "알려")]


def tidy_request(text: str) -> str:
    """빨리·뭉개 말할 때 붙는 군말과 끝맺음을 걷어 냄: '어 클로드 카톡 커주라 빨리' → '카톡 켜줘'.
    명령으로 못 알아들었을 때만 다시 보는 용도 (원래 말로 알아들으면 그대로 씀)."""
    t = (text or "").strip()
    for _ in range(3):
        n = _LEAD.sub("", t)
        n = _TAIL.sub("", n).strip()
        if n == t:
            break
        t = n
    for pat, rep in _SPELL:
        t = pat.sub(rep, t)
    t = _ENDS.sub(lambda m: {"커": "켜", "거": "꺼", "줄려": "줄여", "알랴": "알려"}.get(m.group(1), m.group(1)) + "줘", t)
    return t.strip()


# '유튜브 10초 앞으로', '영상 좀 멈춰', '노래 소리 줄여' — 앞에 무엇을(유튜브·영상·노래) 말해도 재생 조작이면 재생 조작으로
_PLAY_SUBJ = re.compile(r"(유튜브|유투브|youtube|영상|동영상|비디오|노래|음악)\s*(앱|어플)?\s*(에서|을|를|은|는|좀|도)?\s+")
PLAYBACK = {"media", "yt_key", "yt_speed", "volume"}
# '잘못 틀어진 것만 닫아줘', '방금 연 거 닫아', '새로 뜬 창 꺼' — 비서가 방금 연 창 하나만 (어느 길로 와도 똑같이)
RECENT_CLOSE = re.compile(
    r"(잘못|방금|아까|새로|나중에|마지막(?:에|으로)?|두\s*번째|늦게|막|실수로|엉뚱하게|엉뚱한)\s*"
    r"(?:틀어진|틀어\s*진|튼|틀은|틀었던|열린|연|열었던|켜진|켠|켰던|뜬|생긴|나온|띄운|들어온)?\s*"
    r"(?:(?:유튜브|영상|동영상|창|탭|거|것|애|놈|화면)\s*)*(?:만|하나만|하나)?\s*(?:좀\s*)?"
    r"(?:닫아|꺼|없애|종료|치워)")
# '다음꺼', '이전꺼' — 끝의 '꺼'가 '끄다'가 아니라 '것'
_POSS_KKEO = re.compile(r"(다음|이전|전|앞|뒤|내|니|네|저|그|이|요)꺼(?=\s|$)")
# '크롬 창 위로', '카톡 앞으로', '유튜브 창 내려줘', '크롬 최소화' — 이름 붙은 창 하나를 올리거나 내리기
_NAMED_WIN = re.compile(
    r"(?P<name>[가-힣A-Za-z0-9.+]+(?:\s[가-힣A-Za-z0-9.+]+){0,2}?)\s*(?P<chang>창|앱|어플|화면)?\s*(?:을|를|은|는|좀)?\s*"
    r"(?P<act>맨\s*앞으로|앞으로|맨\s*위로|위로|앞에|최소화|내려|숨겨|치워|뒤로\s*보내|최대화|크게)"
    r"\s*(?:와|가져와|가져\s*와|올려|꺼내|띄워|해|가|놔|둬|놓아)?\s*(?:줘|주세요|줄래|요|봐)?")
_NOT_WIN = {"소리", "볼륨", "음량", "밝기", "글씨", "글자", "폰트", "자막", "속도", "배속", "온도", "그", "이", "저", "그거",
            "이거", "저거", "지금", "현재", "앞", "뒤", "다", "전부", "모두", "10초", "영상", "동영상", "노래", "음악"}


def _named_window(t: str) -> Intent | None:
    m = _NAMED_WIN.fullmatch(t)
    if not m:
        return None
    name, act = m.group("name").strip(), re.sub(r"\s", "", m.group("act"))
    if name in _NOT_WIN or re.search(r"\d", name) or (act == "크게" and not m.group("chang")):
        return None
    if act in ("앞으로", "맨앞으로", "위로", "맨위로", "앞에"):
        return Intent("switch_window", {"name": name, "front": True})
    return Intent("window", {"op": "max" if act in ("크게", "최대화") else "min", "name": name})


# 말 앞 군더더기: 빨리·웅얼거리며 말할 때 붙는 '음 그러니까', '그 뭐냐', '아 맞다', '있잖아' (이름에 섞이지 않게)
# (말에서 군더더기를 걷어내는 생각은 OpenLess(MIT)를 참고, 규칙은 우리 것)
_DISFLUENT = re.compile(
    r"^(?:(?:어+|아+|음+|으+|에+|엄+|흠+|응|야|저기요?|(?:그+|저)(?!\s*(?:창|앱|어플|거|것|꺼|걸|건|영상|노래|화면|탭|프로그램|파일|폴더|사진|게임|사람|채널))|막|혹시|아\s*맞다|맞다|그러니까|그니까|그러니깐|그니깐|"
    r"근데|그런데|있잖아|있잖아요|그\s*있잖아|뭐냐|그\s*뭐냐|뭐지|그\s*뭐지|뭐더라|그\s*뭐더라|일단|이제|그래서|"
    r"그러면|그럼|아무튼|암튼|어쨌든)(?:[\s,.~…]+|$))+")


def strip_disfluency(text: str) -> str:
    """'음 그러니까 유튜브 꺼줘' -> '유튜브 꺼줘'. 남는 말이 없으면 그대로. '아니 ...'(고쳐 말하기)는 건드리지 않음."""
    t = (text or "").strip()
    m = _DISFLUENT.match(t)
    if not m:
        return text
    rest = t[m.end():].strip(" ,.~…")
    return rest if rest else text


# 할 일 낱말 끝 바꿈 ('꺼버려', '꺼 주시겠어요', '켜줄 수 있을까', '끄자', '꺼줘봐') -> '꺼줘' 꼴로
_ACT_STEM = r"(꺼|켜|닫아|열어|틀어|멈춰|줄여|키워|올려|내려|띄워|숨겨|넘겨|돌려|바꿔|찾아|보여|재생해|실행해|검색해)"
_END_VARIANTS = re.compile(
    _ACT_STEM + r"\s*(?:버려|버리자|버려줘|버릴래|줘\s*봐|봐\s*줘|봐|볼래|주시겠어요|주시겠어|주실래요|주실래|주실\s*수\s*있어요|"
    r"줄\s*수\s*있을까요?|줄\s*수\s*있어요?|줄래요?|주라|줘요|주세요|줘)(?=[\s?!.~]*$)")
_LET = {"끄자": "꺼줘", "켜자": "켜줘", "닫자": "닫아줘", "열자": "열어줘", "틀자": "틀어줘", "멈추자": "멈춰줘",
        "줄이자": "줄여줘", "키우자": "키워줘", "올리자": "올려줘", "내리자": "내려줘", "넘기자": "넘겨줘", "끌래": "꺼줘",
        "켤래": "켜줘", "닫을래": "닫아줘", "끄고": "꺼줘", "꺼라": "꺼줘", "켜라": "켜줘", "닫아라": "닫아줘"}
# 문장 가운데 끼어든 머뭇거림 ('유튜브 음 꺼줘', '크롬 그 뭐냐 켜줘')
_MID_FILLER = re.compile(r"(?<=\S)\s+(?:음+|으음|엄+|흠+|어+|(?:그\s*)?(?:뭐냐|뭐지|뭐더라|있잖아))(?=\s+\S)")
_VOL_NUM = re.compile(r"^(?:볼륨|소리|음량)\s*(?:을|를)?\s*(\d{1,3})\s*(?:%|퍼센트|프로)?\s*(?:으로|로)?\s*(?:해|맞춰|맞춰줘|해줘|줘)?$")


def canonical_endings(text: str) -> str:
    """빠르게·다르게 끝맺은 명령을 규칙이 아는 꼴로. 뜻은 그대로."""
    t = (text or "").strip()
    if not t:
        return text
    t = _MID_FILLER.sub("", t)
    toks = t.split()
    if toks and toks[-1].rstrip("?!.~") in _LET:
        toks[-1] = _LET[toks[-1].rstrip("?!.~")]
        t = " ".join(toks)
    t = _END_VARIANTS.sub(lambda m: m.group(1) + "줘", t)
    return t


# '그거만 꺼', '크롬만 닫아', '유튜브 창 하나만 꺼' — '~만'·'하나만'은 범위 말이지 이름이 아님
_SCOPE_VERB = r"(?:꺼|끄|닫|열어|열|켜|틀어|종료|없애|치워|올려|내려|띄워|보여)"
_ONLY_TOK = re.compile(r"(?<![가-힣])([가-힣A-Za-z0-9]{1,12}?)(만)(?=\s)")
_ONE_ONLY = re.compile(r"\s*(?:하나|한\s*개|한\s*개씩|딱\s*하나)\s*만?(?=\s)")
# '크롬만 빼고 다 꺼', '유튜브 빼고 다 닫아' — 남길 것만 말함: 그 이름을 닫으면 정반대 (이름 맞추기로 넘기지 않음)
_EXCEPT_ALL = re.compile(r"(빼고|말고|제외하고|두고|남기고)\s*(?:나머지\s*)?(?:다|전부|모두|싹\s*다)?\s*(?:좀\s*)?" + _SCOPE_VERB)
_REF_STEM = {"그거", "그것", "이거", "이것", "저거", "저것", "얘", "쟤", "걔", "요거", "이놈", "그놈", "저놈"}


def scope_only(text: str) -> tuple[str, bool]:
    """'그거만 꺼' -> ('그거 꺼', True), '크롬 하나만 닫아' -> ('크롬 닫아', True). 바뀐 게 없으면 (원래 말, False)."""
    n = normalize(text)
    if not re.search(_SCOPE_VERB, n):
        return text, False
    out = _ONE_ONLY.sub("", n)
    def _strip(m):
        stem = m.group(1)
        if len(stem) < 1 or stem in ("다", "조금", "좀", "잠깐", "만", "이", "그", "저", "얼", "이제"):
            return m.group(0)
        return stem
    out = _ONLY_TOK.sub(_strip, out + " ").strip()
    out = re.sub(r"\s{2,}", " ", out)
    return (out, True) if out != n else (text, False)


# 말 첫 음절이 잘려 들린 이름 ('튜브 꺼', '롬 꺼', '카오톡 열어', '륨 줄여') — 문장 맨 앞에서 딱 한 음절만 빠진 경우
CLIP_NAMES = ["유튜브", "크롬", "카톡", "카카오톡", "볼륨", "디스코드", "스팀", "넷플릭스", "스포티파이", "메모장",
              "계산기", "엑셀", "탐색기", "멜론", "노션", "엣지", "파워포인트", "포토샵", "일러스트", "치지직", "트위치"]
_CLIP_JOSA = re.compile(r"(에서|으로|로|에|을|를|은|는|도|좀|앱|창)$")
_CLIP_ACT = re.compile(r"(켜|꺼|끄|열|닫|틀|줄여|키워|올려|내려|위로|앞으로|종료|띄워|보여)")
_CLIP_NOT = {"음", "어", "아", "그", "저", "이", "다음", "이전", "소리", "창", "앱", "거", "것", "좀", "막"}


LIVE_CLIP_NAMES: list[str] = []      # 지금 열린 창의 프로그램·사이트 이름, 등록한 앱 이름 (PC 안에서만, 비서가 채움)


def set_live_names(names) -> None:
    """'디코 꺼'처럼 잘린 이름을 고칠 때 쓸 지금 열린 창·등록한 앱 이름. 한글·영문 낱말 하나짜리만."""
    out = []
    for n in names or []:
        n = normalize(str(n or "")).strip()
        if 2 <= len(n) <= 12 and " " not in n and n not in out and n not in CLIP_NAMES:
            out.append(n)
    LIVE_CLIP_NAMES[:] = out[:40]


def repair_clipped(text: str) -> str:
    """'튜브 꺼' -> '유튜브 꺼'. 말 시작이 잘려 첫 음절이 빠진 것만 (한 음절, 문장 맨 앞, 할 일 낱말이 있을 때)."""
    n = normalize(text)
    toks = n.split()
    if len(toks) < 2 or not _CLIP_ACT.search(" ".join(toks[1:])):
        return text
    first = toks[0]
    m = _CLIP_JOSA.search(first)
    core, tail = (first[:m.start()], first[m.start():]) if m and m.start() > 0 else (first, "")
    names = CLIP_NAMES + [n for n in LIVE_CLIP_NAMES if n not in CLIP_NAMES]
    if not core or core in _CLIP_NOT or core in names:
        return text
    # 열린 창 이름은 고정 목록보다 덜 확실하니 두 음절 이상 남았을 때만
    hits = [nm for nm in names if nm.endswith(core) and len(nm) - len(core) == 1
            and (len(core) >= 2 or (len(nm) == 2 and nm in CLIP_NAMES))]
    hits = list(dict.fromkeys(hits))
    if len(hits) != 1:
        return text
    return " ".join([hits[0] + tail] + toks[1:])


def parse(text: str, learned: list[dict] | None = None) -> Intent:
    text = strip_disfluency(text)
    text = repair_clipped(text)
    text = canonical_endings(text)
    if _EXCEPT_ALL.search(normalize(text)):
        return Intent("chat", {"text": text})
    text, _only = scope_only(text)
    mv = _VOL_NUM.match(normalize(text))
    if mv and 0 <= int(mv.group(1)) <= 100:
        return Intent("volume", {"dir": "set", "amount": int(mv.group(1))})
    nt = normalize(text)
    if RECENT_CLOSE.search(nt) and not re.search(r"(분|초|시간)\s*(?:뒤|후)", nt):
        return Intent("close_recent", {"name": ""})
    if _POSS_KKEO.search(nt):
        text = _POSS_KKEO.sub(r"\1 거", nt)
    one = _parse(text, learned)
    if one.kind in PLAYBACK or one.kind == "multi":
        return one
    for t in dict.fromkeys([normalize(text), tidy_request(text) or ""]):
        m = _PLAY_SUBJ.match(t)
        if m and t[m.end():].strip():
            rest = _parse(t[m.end():], learned)
            if rest.kind in PLAYBACK or (rest.kind == "window" and rest.params.get("op", "").startswith("fullscreen")):
                return rest
    stolen_kakao = one.kind == "kakao" and re.fullmatch(r"(창|화면|앱)\s*(뒤로|아래로|밑으로)?", str(one.params.get("topic") or ""))
    if one.kind in ("chat", "youtube", "close_app", "switch_window", "open_app") or stolen_kakao:
        for t in dict.fromkeys([normalize(text), tidy_request(text) or ""]):
            w = _named_window(t) if t else None
            if w and not (one.kind == "switch_window" and w.kind == "switch_window"):
                return w
    return one


def _parse(text: str, learned: list[dict] | None = None) -> Intent:
    one = _parse_two(text, learned)
    if one.kind == "chat":
        tidy = tidy_request(text)
        if tidy and tidy != text.strip():
            two = _parse_two(tidy, learned)
            if two.kind not in ("chat", "empty"):
                return two
    return one


def _parse_two(text: str, learned: list[dict] | None = None) -> Intent:
    one = _parse_one(text, learned)
    t = normalize(text)
    if one.kind in MULTI_OK and not re.search(r"(고|서|그리고)\s", t):
        return one
    if one.kind == "hotkey" and one.params.get("keys") == ["win", "printscreen"]:
        return one
    for left, right in split_compound(t):
        a, b = _parse_one(left, learned), _parse_one(right, learned)
        if a.kind in MULTI_OK and b.kind in MULTI_OK:
            steps = [(a.kind, a.params, left), (b.kind, b.params, right)]
            # "유튜브 켜고 아이유 노래 틀어줘": 유튜브 여는 건 뒤 단계가 알아서 함
            if b.kind == "youtube" and a.kind in ("open_site", "open_app", "youtube") and "유튜브" in left and not a.params.get("query"):
                steps = steps[1:]
            if len(steps) == 1:
                return Intent(b.kind, b.params)
            return Intent("multi", {"steps": steps})
    return one


def _parse_one(text: str, learned: list[dict] | None = None) -> Intent:
    raw = text
    t = normalize(normalize_colloquial(text))
    if not t:
        return Intent("empty")
    # 이름만 부른 경우 ('클로드', '클로드야') — 앱 열기가 아니라 대답만 하고 계속 들음
    if re.fullmatch(r"(헤이\s*)?(클로드|클라우드|claude|클로디|크로드)\s*(야|아|씨|님|요)?\s*[?!.~]*", t):
        return Intent("wake_only")
    # 말끝 존댓말·반말 꼬리 정리 ("틀어줘요" -> "틀어줘", "찾아 줘라" -> "찾아 줘", "줄래요" -> "줄래")
    t = re.sub(r"(줘|봐|줄래|해|켜|틀어|열어|찾아)\s*(요|라|용)$", r"\1", t)
    # 앞에 붙은 군말 떼기 ('아 유튜브 멈춰', '잠깐만 볼륨 줄여', '저기 크롬 켜 줘') — 뒤에 시킬 말이 있을 때만
    for _ in range(2):
        m = re.match(r"(아|음|흠|야|저기|저기요|잠깐만|잠깐|잠시만|자|아니\s*그게)\s+(?=\S+\s+\S)(?!(기다려|있어|그만|조용))", t)
        if not m:
            break
        t = t[m.end():]

    # 0) 배운 명령이 먼저
    if learned:
        cmd = match_learned(t, learned)
        if cmd:
            return Intent("learned", {"command": cmd})

    # 0-1) 받아쓰기 엔진 비교
    if _has(t, "받아쓰기", "음성 인식", "음성인식", "인식") and _has(t, "비교", "테스트", "시험", "재 봐", "재봐", "측정"):
        return Intent("stt_bench")

    # 0-2) 예약 허용 스위치
    if _has(t, "예약") and _has(t, "허용"):
        if _has(t, "꺼", "끄", "막아", "하지 마", "하지마", "취소", "off", "오프"):
            return Intent("booking_toggle", {"on": False})
        return Intent("booking_toggle", {"on": True})

    # 0-2a) 알림 읽어 주기 (카톡 창은 열지 않음, 이미 온 알림만 다시 읽음)
    if re.search(r"(알림|카톡|카카오톡)\s*(읽어\s*주기|읽기|읽어 주는 거)\s*(를|을)?\s*(꺼|끄|그만|하지 마)", t) or \
            re.search(r"(알림|카톡|카카오톡)\s*(소리\s*내\s*)?읽어\s*주지\s*마", t):
        return Intent("notify_toggle", {"on": False})
    if re.search(r"(알림|카톡|카카오톡)\s*(읽어\s*주기|읽기|읽어 주는 거)\s*(를|을)?\s*(켜|다시 해)", t):
        return Intent("notify_toggle", {"on": True})
    m_app = re.search(r"(카톡|카카오톡|디스코드|메일|문자|슬랙|팀즈|텔레그램)", t)
    if re.search(r"(뭐|무슨|어떤)\s*(알림|카톡|메시지|문자|연락)?\s*(이|가)?\s*(왔|온)", t) or \
            re.search(r"(알림|카톡|카카오톡|메시지|문자|연락|디스코드|메일)\s*(온 거|온거|왔어|왔나|왔니|온 게|들어온|와\s*있|온 것)", t) or \
            re.search(r"(누가|누구)\s*(카톡|카카오톡|메시지|문자|연락)?\s*(보냈|했)", t) or \
            re.search(r"(알림|카톡|카카오톡|메시지|디스코드)\s*(온 거\s*)?(좀\s*)?(다시\s*)?(읽어|들려)", t):
        app = ""
        if m_app:
            app = {"카톡": "카카오톡", "문자": "휴대폰과 연결"}.get(m_app.group(1), m_app.group(1))
        return Intent("notify_read", {"app": app})

    # 0-2b) 최근 기록 지우기 / 다시 하기 ('어제 찾던 거', '아까 보던 영상 다시', '그거 다시')
    if re.search(r"(기록|대화 기억|최근 기억|본 거 기억|찾은 거 기억|한 거 기억)\s*(을\s*|를\s*)?(다\s*|전부\s*|모두\s*|싹\s*)?(지워|삭제|없애)", t):
        return Intent("history_forget")
    if re.fullmatch(r"(내\s*)?기억\s*(을\s*|를\s*)?(다\s*|전부\s*|모두\s*|싹\s*)?(지워|삭제|없애)(\s*줘|\s*줄래|\s*주세요)?", t):
        return Intent("recipe_forget", {"all": True})
    if re.fullmatch(r"(내\s*)?메모\s*(를\s*|들\s*)?(다\s*|전부\s*|모두\s*|싹\s*)(지워|삭제|없애|비워)(\s*해)?(\s*줘|\s*줄래|\s*주세요)?", t):
        return Intent("recipe_forget", {"all": True})     # 다 지우기 전에 한 번 되물음
    _DEL = r"(지워|삭제|없애|취소)(\s*해)?(\s*줘|\s*줄래|\s*주세요)?"
    if re.fullmatch(r"(방금|아까|마지막|마지막에|최근|조금 전|좀 전)\s*(에\s*)?(한\s*|적은\s*|쓴\s*|남긴\s*)?(거\s*|것\s*)?"
                    r"메모\s*(는\s*|를\s*|도\s*)?" + _DEL, t):
        return Intent("recipe_forget", {"last": True})
    if re.fullmatch(r"(내\s*)?메모\s*(좀\s*|하나\s*)?(는\s*|를\s*)?" + _DEL, t):
        return Intent("recipe_forget", {"ask": True})
    m = re.fullmatch(r"(.+?)\s*메모\s*(는\s*|를\s*|도\s*)?(지워|삭제|없애)(\s*해)?(\s*줘|\s*줄래|\s*주세요)?", t)
    if m and not re.search(r"(다|전부|모두|싹)$", m.group(1)):
        return Intent("recipe_forget", {"phrase": m.group(1).strip()})
    import pc_commands as _pcu
    if _pcu.is_undo(t):
        return Intent("undo", {"ctrlz": "실행" in t})
    if re.fullmatch(r"(오늘|어제)\s*(내가\s*)?(한\s*(일|거|것)|하루)\s*(좀\s*)?(알려\s*줘|말해\s*줘|정리해\s*줘|정리|뭐야|뭐였어|요약해\s*줘)", t):
        return Intent("recall", {"when": t[:2], "kinds": [], "words": "", "ask": True, "summary": True})
    import history as _history
    rc = _history.parse(t)
    if rc:
        return Intent("recall", {"when": rc.when, "kinds": list(rc.kinds), "words": rc.words, "ask": rc.ask})

    # 0-3) 기억한 화면 조작 잊기
    if re.search(r"(잊어|잊어버려|잊어 버려|까먹어|기억\s*(지워|삭제|빼)|(기억한|기억해 둔)\s*(거|것)\s*(다\s*|전부\s*|모두\s*)?(지워|삭제))", t):
        if _has(t, "기억") and _has(t, "다 ", "전부", "모두", "싹") or re.search(r"(기억한|기억해 둔)\s*(거|것)\s*다", t):
            return Intent("recipe_forget", {"all": True})
        rest = re.sub(r"(잊어\s*버려|잊어버려|잊어|까먹어|기억(에서)?\s*(지워|삭제|빼)\S*|(기억한|기억해 둔)\s*(거|것)?|지워\S*|삭제\S*)(\s*줘|\s*줄래)?", " ", t)
        rest = re.sub(r"\b(그거|그것|이거|이것|방금\s*(한\s*)?(거|것)|아까\s*(한\s*)?(거|것)|방금|아까)(은|는|을|를|도)?\b", " ", rest)
        rest = re.sub(r"(은|는|을|를|그건|건)\s*$", "", rest.strip()).strip()
        rest = re.sub(r"\s*(거|것|방법|순서)$", "", rest).strip()
        rest = re.sub(r"(하는|는)$", "", rest).strip()
        return Intent("recipe_forget", {"phrase": rest or None})

    # 0-4) 화면 보고 직접 하기
    if re.search(r"(화면\s*(을\s*)?(보고|보면서)|마우스로|직접\s*(해|눌러|조작|클릭)|네가\s*직접|니가\s*직접|알아서\s*(눌러|클릭))", t):
        return Intent("computer", {"goal": raw})

    # 0-4b) 지금 화면 보고 답하기 ('이거 뭐야', '번역해 줘', '이 에러 뭐야')
    import screen_ask as _screen_ask
    sa = _screen_ask.detect(t)
    if sa:
        return Intent("screen_ask", sa)

    # 0-5) 사진 닫기 / 사진 보여 주기 / 찾아서 말로 알려 주기
    if re.fullmatch(r"(이\s*|지금\s*)?창\s*(좀\s*)?(내려|내려\s*줘|내려\s*놔)", t):
        return Intent("window", {"op": "min"})
    if re.search(r"^(사진|이미지|그림|미리보기|사진 창|창)?\s*(좀\s*)?(닫아|치워|꺼|없애|내려)\s*(줘|줄래)?$", t) and \
            (_has(t, "사진", "이미지", "그림", "미리보기", "창") or t.startswith("닫아")):
        return Intent("image_close")
    m = re.search(r"^(.+?)\s*(?:의\s*)?(?:사진|이미지|그림|짤|모습)\s*(?:좀\s*|들\s*)?(?:보여|띄워|찾아|보고 ?싶)", t)
    if m:
        q = _image_query(m.group(1))
        if q:
            return Intent("image", {"query": q, "ask": False})
    m = re.search(r"^(.+?)\s*(?:어떻게 ?생겼|어떻게 ?생긴|생김새|어떤 모습|어떻게 ?생김)", t)
    if m:
        q = _image_query(m.group(1))
        if q:
            return Intent("image", {"query": q, "ask": True})
    m = re.search(r"^(.+?)\s*(?:좀\s*)?(?:검색|찾아|알아)\s*(?:해)?\s*(?:서|가지고|보고|봐서)\s*"
                  r"(?:나한테\s*|말로\s*)?(?:알려|말해|읽어|대답|설명|요약)", t)
    if m:
        q = re.sub(r"\s*(을|를|좀)$", "", _strip_filler(m.group(1))).strip()
        if q:
            return Intent("web_answer", {"query": q})

    # 1) 새 명령 배우기
    if (_has(t, "명령") and _has(t, "배워", "만들어", "추가", "등록", "가르쳐")) or \
            re.search(r"앞으로\s.*(라고|하면)\s", t):
        return Intent("learn", {"request": raw})

    # 2) 전원
    if _has(t, "종료 취소", "끄지 마", "끄지마", "종료하지 마", "꺼지지 마"):
        return Intent("power", {"cmd": "cancel"})
    md = re.search(r"(\d+|[가-힣]{1,4})\s*(분|시간)\s*(반\s*)?(뒤|후|있다가|지나서|지나면)\s*(에|에는)?", t)
    delay = 0
    if md:
        n = korean_number(md.group(1))
        if n:
            delay = int(n * (3600 if md.group(2) == "시간" else 60) + (1800 if md.group(3) else 0))
    if re.search(r"(컴퓨터|컴|피씨|pc|피시|전원|시스템)\s*(좀\s*)?(꺼|끄|종료|셧다운)", t) or t in ("셧다운", "시스템 종료") or \
            (delay and md.start() == 0 and re.fullmatch(r"(뒤|후|있다가|지나서|지나면)?\s*(에|에는)?\s*(좀\s*)?(꺼|꺼 ?줘|꺼 ?줄래|끄자|종료해 ?줘?)",
                                                   t[md.end():].strip())):
        return Intent("power", {"cmd": "shutdown", "confirm": True, "delay": delay})
    if delay and re.search(r"(컴퓨터|컴|피씨|pc)\s*(좀\s*)?(재워|절전)", t):
        return Intent("power", {"cmd": "sleep", "confirm": True, "delay": delay})
    if _has(t, "재부팅", "리부트") or (_has(t, "재시작", "다시 시작") and not re.search(
            r"(타이머|알람|알림|노래|음악|영상|게임|다운로드|유튜브|앱|프로그램|크롬|카톡|처음부터)", t)):
        return Intent("power", {"cmd": "restart", "confirm": True})
    if _has(t, "절전", "잠자기", "슬립 모드", "슬립모드") or re.search(r"(컴퓨터|컴|피씨|pc)\s*(좀\s*)?재워", t):
        return Intent("power", {"cmd": "sleep", "confirm": True})
    if _has(t, "화면 잠가", "화면 잠금", "화면잠금", "컴퓨터 잠가", "잠금 화면", "pc 잠가"):
        return Intent("power", {"cmd": "lock"})

    # 2-1) 창·설정·클립보드·입력·닫기 같은 PC 조작
    # '그만 틀어', '유튜브 그만 틀어' = 지금 나오는 걸 멈춤 ('그만'이라는 앱/영상을 찾지 않음). '또 틀어' = 다시 재생
    if re.fullmatch(r"(이제\s*)?(유튜브|유투브|영상|동영상|노래|음악|그거|이거|그\s*영상|그\s*노래)?\s*(는\s*|좀\s*)?(이제\s*)?그만\s*"
                    r"(틀어|틀어도\s*돼|재생해|봐|볼래|볼게|들을래|들을게|들어|나와도\s*돼)(\s*(줘|요|주세요))?", t):
        return Intent("media", {"cmd": "play_pause"})
    if re.fullmatch(r"(그거\s*|영상\s*|노래\s*)?(또|계속|이어서)\s*(틀어|재생해)(\s*(줘|줄래|요|주세요))?", t):
        return Intent("media", {"cmd": "play_pause"})

    import pc_commands as _pc
    pc = _pc.parse_pc(t, raw)
    if pc:
        return Intent(pc[0], pc[1])

    # 말하는 방식 ('천천히 말해 줘', '좀 더 짧게 말해') — 기억해 두고 계속 그렇게
    import talk_style as _ts
    st = _ts.parse(t)
    if st:
        return Intent("talk_style", st)

    # 2-2) 조용히 (말하는 중이 아닐 때 들어온 '그만', '조용히 해')
    if re.fullmatch(r"(아\s*|아니\s*|이제\s*|잠깐\s*|잠깐만\s*|일단\s*|제발\s*)?(그만|그만해|조용히|조용히 해|조용|쉿|됐어|됐어요|됐다|됐고)(\s*(좀|줘|해 ?줘|요))?"
                    r"(\s*(그만|그만해|됐어|됐다|말해|말하고|얘기해|이야기해|말\s*안\s*해도\s*돼)(\s*(줘|요))?)?", t):
        return Intent("hush")
    # '아냐 됐어', '어 됐어', '아니 잠깐만', '그만해 그만해' — 앞에 붙은 말·되풀이를 걷고 보면 멈춤·취소
    from confirm_reply import interjection as _ij
    _k = _ij(t)
    if (_k == "cancel" and not re.search(r"멈춰|스톱", t)) or (_k == "hold" and re.search(r"잠깐|잠시|기다려", t)):
        return Intent("hush")
    # '잠깐만', '잠깐 기다려 봐' — 말을 멈추고 듣기만 함 (생각할 틈)
    if re.fullmatch(r"(아\s*)?(잠깐|잠깐만|잠시만|잠깐만요|잠시만요)(\s*(기다려|기다려\s*봐|기다려\s*줘|있어\s*봐|있어\s*줘))?", t):
        return Intent("hush")

    # 뭘 할 수 있는지 ('뭐 할 수 있어', '할 줄 아는 거 알려줘')
    if re.fullmatch(r"(너\s*)?(뭐|무엇|뭘|어떤 거|어떤 것)\s*(을|를)?\s*(할 수 있어|할 줄 알아|할 줄 아니|해 줄 수 있어|할 수 있니|할 수 있는데)|"
                    r"(너\s*)?(할 수 있는|할 줄 아는)\s*(거|것|게|기능)\s*(뭐야|뭐 있어|알려 ?줘|말해 ?줘)|(기능|명령어)\s*(뭐 있어|알려 ?줘|목록)|도움말", t):
        return Intent("help")

    # 메모 ('메모해 줘 우유 사기', '우유 사기 메모해 줘', '메모 읽어 줘') — PC 안 파일에만 적음
    if re.fullmatch(r"(메모|메모장)\s*(읽어|들려|보여|뭐 있어|뭐 했지|뭐였지)\s*(줘|줄래)?|(내\s*)?메모\s*(한\s*거|한\s*것|해\s*둔\s*거|해\s*놓은\s*거|적은\s*거)?\s*(좀\s*)?(뭐야|뭐였어|알려\s*줘|읽어\s*(줘|줄래)?|들려\s*(줘|줄래)?|보여\s*(줘|줄래)?|말해\s*(줘|줄래)?)", t):
        return Intent("memo_read")
    m = re.fullmatch(r"(?:메모\s*(?:좀\s*)?(?:해\s*줘|해 ?줄래|해|하자|해 둬|해놔|해 놔)|적어\s*둬)\s*(.+)", t) or \
        re.fullmatch(r"(.+?)\s*(?:라고|이라고)?\s*메모\s*(?:좀\s*)?(?:해\s*줘|해 ?줄래|해|하자|해 둬|해놔|해 놔|남겨\s*줘)", t)
    if m and m.group(1).strip() and len(m.group(1)) <= 80:
        return Intent("memo_add", {"text": m.group(1).strip()})
    # '기억해 둬' — 같은 메모 파일에 적고, 대답할 때 참고함 ('내 차는 아반떼야 기억해 둬', '기억해 줘 금요일 회식')
    if re.fullmatch(r"(내가\s*)?(기억해\s*(달라고|두라고)\s*한|기억해\s*둔|기억하라고\s*한)\s*(거|것|게)\s*(뭐야|뭐였지|뭐 있어|알려\s*줘|말해\s*줘|뭐였어)", t):
        return Intent("memo_read")
    _KEEP = r"(?:꼭\s*)?(?:기억해\s*(?:둬|줘|놔|놔\s*줘|둬\s*줘|두세요|주세요|놓아\s*줘)|잊지\s*(?:마|말아\s*줘|말고\s*기억해\s*줘))"
    m = re.fullmatch(_KEEP + r"\s*(.+)", t) or re.fullmatch(r"(.+?)\s*(?:라고|이라고|다고|인 거|는 거|란 거)?\s*" + _KEEP, t)
    if m and m.group(1).strip() and len(m.group(1)) <= 80 and not re.fullmatch(r"(이거|그거|저거|이것|그것|방금 거|아까 거|이 순서|이렇게|이 방법)", m.group(1).strip()):
        return Intent("memo_add", {"text": m.group(1).strip(), "fact": True})

    # 간단한 계산은 바로 ("2 더하기 3은?", "15 곱하기 4")
    ans = calc(t) or calc(raw) or percent(raw)
    if ans:
        return Intent("calc", {"say": ans})

    # 시간 묻기 ("시간 알려줘")는 알림보다 먼저
    if (_has(t, "시간 알려", "현재 시간", "지금 시간") or re.search(r"(지금\s*)?몇\s*시(야|에요|예요|지|니|냐|인지)", t)) \
            and not _PLAN_TIME.search(t):
        return Intent("time")

    # 3) 알림/타이머 목록·취소
    # '5분 더', '타이머 3분 연장해 줘', (울린 뒤) '5분만 더 잘게', '조금만 더 잘래'
    m = re.fullmatch(r"(?:(?:알람|알림|타이머)\s*(?:을|를)?\s*)?(\d+)\s*분\s*(?:만)?\s*(?:더\s*)?"
                     r"(연장|늘려|추가|미뤄|자고|잘게|잘래|잘게요|잘래요|잘\s*거야)?\s*(?:해\s*줘|해|줘|줄래|주세요)?", t)
    if m and (re.search(r"분\s*(만)?\s*더", t) or m.group(2)):
        return Intent("reminder_extend", {"minutes": int(m.group(1))})
    if re.fullmatch(r"(조금|좀|쪼금)\s*(만)?\s*더\s*(자고|잘게|잘래|잘게요|잘래요|잘\s*거야)\s*(싶어)?", t):
        return Intent("reminder_extend", {"minutes": 5})
    if re.fullmatch(r"(?:방금\s*|그\s*)?타이머\s*(?:를\s*)?(?:다시\s*(?:시작|맞춰|돌려|켜)|처음부터)\s*(?:해\s*줘|해|줘|줄래|주세요)?", t):
        return Intent("reminder_again")
    # '알람 일곱 시로 바꿔 줘', '여섯 시 알람 일곱 시 반으로 옮겨 줘', '내일 아침 알람 여덟 시로'
    m = re.fullmatch(r"(.*?)(알람|알림)\s*(?:을|를)?\s*(.+?)\s*(?:으로|로)\s*(?:좀\s*)?(바꿔|옮겨|미뤄|당겨|변경해|수정해)?\s*(?:줘|줄래|주세요|봐)?", t)
    if m and (m.group(4) or (re.search(r"시", m.group(3)) and not re.search(r"(맞춰|설정|해\s*줘|켜)", t))):
        nw = parse_reminder(m.group(3) + " 알람")
        if nw and nw.kind != "timer":
            mv = {**cancel_target((m.group(1) or "") + " 알람"), "due": nw.due}
            mv.pop("all", None)
            # '일곱 시로'처럼 오전/오후·날이 없으면, 원래 알림과 같은 날 가까운 쪽(아침 알람이면 아침)으로 맞춤
            mv["free"] = not re.search(r"(오전|오후|아침|저녁|밤|새벽|낮|점심|내일|모레|오늘|요일|매일)", m.group(3))
            return Intent("reminder_move", mv)
    if _has(t, "알림", "알람", "타이머", "리마인드") and _has(t, "목록", "뭐 있", "뭐있", "몇 개", "확인", "남았", "뭐야", "언제야", "몇 시야"):
        return Intent("reminder_list", {"left": bool(re.search(r"(얼마나|몇\s*분)\s*남", t)) or (_has(t, "타이머") and _has(t, "남았"))})
    if _has(t, "알림", "알람", "타이머") and (_has(t, "취소", "지워", "삭제", "꺼", "없애") or
                                       (_has(t, "타이머") and re.search(r"(멈춰|정지|그만|스톱|스탑)", t))):
        ct = cancel_target(re.sub(r"(멈춰|정지|그만|스톱|스탑)", "꺼", t))
        if _has(t, "타이머") and not ct.get("all") and set(ct) == {"all"}:
            ct["kind"] = "timer"
        return Intent("reminder_cancel", ct)

    # 4) 알림/타이머 맞추기 ('알려줘'만 있으면 질문일 수 있어서 시간이 있거나 '이따가' 같은 말이 있을 때만)
    # '3분만 재 줘', '30초 세 줘' = 타이머
    m = re.fullmatch(r"(.*?(분|초|시간))\s*(만|정도|동안)?\s*(재|세|재어|세어)\s*(줘|줄래|봐|주세요)", t)
    if m and parse_reminder(m.group(1) + " 타이머"):
        t = m.group(1) + " 타이머"
    if _has(t, "알려", "알림", "알람", "타이머", "깨워", "리마인드"):
        pr = parse_reminder(t)
        if pr:
            params = {"due": pr.due, "label": ("기상" if pr.label == "알림" and "깨워" in t else pr.label), "kind": pr.kind}
            if pr.repeat:
                params["repeat"] = pr.repeat
            return Intent("reminder", params)
        if _has(t, "알림", "알람", "타이머", "깨워", "리마인드") or \
                re.search(r"(이따가?|나중에|있다가|이따 ?가|잊지 않게|까먹지 않게).*알려", t) or \
                (re.search(r"(먹고|끝나고|끝나면|할\s*때|갈\s*때|올\s*때|나갈\s*때|퇴근|출근|자기\s*전|하기\s*전|도착하면)"
                           r"\S*\s*(?:\S+\s*){0,2}?(?:좀\s*)?(?:다시\s*)?알려\s*(줘|줄래|주세요|줘요)\??$", t)
                 and not re.search(r"(는지|은지|인지|시간|뭐|언제|어디|어떻게|얼마|몇|날씨|뉴스|맛집|미세먼지|교통|길|버스|지하철)", t)):
            return Intent("reminder_ask", {"request": raw})

    # 5) 저장
    if _has(t, "캡처", "캡쳐", "스크린샷", "화면 찍어") and re.search(r"(저장|파일로)", t):
        return Intent("hotkey", {"keys": ["win", "printscreen"], "say": "화면을 찍어서 사진 폴더의 스크린샷에 저장했어요."})
    if _has(t, "다른 이름으로 저장"):
        return Intent("hotkey", {"keys": ["ctrl", "shift", "s"], "say": "다른 이름으로 저장 창을 열었어요"})
    if re.search(r"(^|\s)(저장|세이브)(해|좀|하자|해줘|해 줘|부탁|$)", t) or t in ("저장", "저장해", "세이브"):
        return Intent("hotkey", {"keys": ["ctrl", "s"], "say": "저장했어요"})

    # 6) 캡처
    if _has(t, "캡처", "캡쳐", "스크린샷", "화면 찍어"):
        return Intent("hotkey", {"keys": ["win", "shift", "s"], "say": "캡처 도구를 열었어요"})

    # 7) 볼륨
    if _has(t, "볼륨", "소리", "음량", "사운드"):
        m = re.search(r"(\d+|[가-힣]+)\s*(?:퍼센트|%)?\s*(?:으로|로)\s*(?:맞춰|해|바꿔|설정|줄여|올려|내려|키워|$)", t)
        if m:
            n = korean_number(m.group(1))
            if n is not None:
                return Intent("volume", {"dir": "set", "amount": max(0, min(100, n))})
        if _has(t, "최대", "최고", "끝까지", "제일 크게", "100"):
            return Intent("volume", {"dir": "set", "amount": 100})
        if re.search(r"(반|절반|중간)\s*(으로|만|정도)", t):
            return Intent("volume", {"dir": "set", "amount": 50})
        if _has(t, "최소", "제일 작게"):
            return Intent("volume", {"dir": "set", "amount": 5})
        if re.search(r"(음소거|뮤트)\s*(좀\s*)?(풀|해제|끝)", t) or \
                re.search(r"(소리|볼륨|음량|사운드)\s*(좀\s*)?(다시\s*)?(켜|살려|돌려|나오게|들리게)", t):
            return Intent("volume", {"dir": "mute_off"})
        if _has(t, "음소거", "뮤트", "꺼", "끄", "없애"):
            return Intent("volume", {"dir": "mute_on"})
        if _has(t, "올려", "키워", "크게", "높여", "업"):
            big = _has(t, "많이", "확", "엄청", "더 크게")
            return Intent("volume", {"dir": "up", "amount": 20 if big else 10})
        if _has(t, "내려", "줄여", "작게", "낮춰", "다운"):
            big = _has(t, "많이", "확", "엄청")
            return Intent("volume", {"dir": "down", "amount": 20 if big else 10})

    # 8) 음악/영상 조작
    if _has(t, "다음 곡", "다음 노래", "다음 영상", "다음 거", "넘겨"):
        return Intent("media", {"cmd": "next"})
    if _has(t, "이전 곡", "이전 노래", "전 곡", "이전 영상"):
        return Intent("media", {"cmd": "prev"})
    mc = media_control(t)
    if mc:
        return Intent("media", {"cmd": mc})
    if re.fullmatch(r"(음악|노래|영상|동영상)\s*(좀\s*)?(꺼|꺼 ?줘|꺼 ?봐|꺼 ?줄래|멈춰|멈춰 ?줘|멈춰 ?봐|그만|정지|일시 ?정지)", t):
        return Intent("media", {"cmd": "play_pause"})
    if re.fullmatch(r"(아무\s*)?(노래|음악)\s*(좀|하나|아무거나)?\s*(틀어|켜|들려)\s*(줘|줄래|봐)?", t):
        return Intent("youtube", {"query": "요즘 인기 노래 모음", "play": True})
    if re.fullmatch(r"(다른\s*)?창\s*(좀\s*)?(바꿔|넘겨|전환해?)\s*(줘)?", t):
        return Intent("hotkey", {"keys": ["alt", "tab"], "say": "창을 바꿨어요."})
    if re.fullmatch(r"(음소거|뮤트)( ?해| ?해 ?줘| ?좀 해 ?줘)?", t):
        return Intent("volume", {"dir": "mute_on"})

    # 7-9) 업데이트
    if _has(t, "업데이트") and _has(t, "확인", "있어", "해 줘", "해줘", "해봐", "해 봐", "찾아", "받아"):
        return Intent("update_check")
    if re.search(r"(지금|너|비서|프로그램)?\s*(몇 버전|버전 (뭐|알려|몇))", t):
        return Intent("version")

    # 8-0) 비서 창 말로 다루기, 스크롤
    if re.search(r"(팝업|창으로|따로)\s*(으로|로)?\s*(빼|띄워|떼|분리)", t):
        return Intent("ui", {"action": "popup"})
    if re.search(r"(노치|위에|위로|원래대로)\s*(로|으로|에)?\s*(붙여|돌아가|넣어|돌려)", t):
        return Intent("ui", {"action": "notch"})
    m = re.search(r"(맨 ?위로|맨 ?아래로|맨 ?밑으로|위로|아래로|밑으로)?\s*(스크롤|화면)\s*(좀)?\s*(맨 ?위로|맨 ?아래로|맨 ?밑으로|위로|아래로|밑으로)?\s*(내려|올려|가)", t)
    if m and _has(t, "스크롤") or re.fullmatch(r"(화면\s*)?(좀 )?(더 )?(아래로 |밑으로 |위로 )?(좀 )?(더 )?(내려|올려)( ?줘| ?봐)?", t):
        d = "up" if "올려" in t or "위" in t else "down"
        if "맨" in t:
            d = "top" if d == "up" else "bottom"
        return Intent("ui", {"action": "scroll", "dir": d, "times": 1})

    # 8-1) 카톡 보내기 ("민수한테 카톡으로 오늘 늦는다고 보내줘") - 보내기 전에 꼭 확인받음
    if _has(t, "카톡", "카카오톡") and re.search(r"(보내|전해|남겨|써)", t):
        to, topic = _split_message(t, r"(카카오톡|카톡)\s*(으로|로|에)?")
        return Intent("kakao", {"to": to, "topic": topic})

    # 8-1b) 앱 이름 없이 전해 달라는 말 ('민수한테 늦는다고 전해 줘') — 카톡으로 쓰고, 보내기 전에 꼭 확인받음
    m = re.fullmatch(r"(\S+?)\s*(?:한테|에게|께|님께|님한테)\s+(.+?(?:다고|라고|냐고|자고|래|대|달라고))\s*(?:좀\s*)?"
                     r"(?:전해|전달해|말해|얘기해)\s*(?:줘|줄래|주세요|봐|줄 수 있어)?", t)
    if m and m.group(1) not in ("나", "저", "내", "제", "날"):
        return Intent("kakao", {"to": re.sub(r"님$", "", m.group(1)) or None, "topic": m.group(2).strip()})

    # 8-2) 메일 쓰기 ("민수한테 회의 자료 보낸다고 메일 써줘") - 보내기는 사용자이 누름
    if re.search(r"(메일|이메일|email)", t) and re.search(r"(써|작성|보내|답장)", t) and \
            not re.search(r"(메일|이메일)\s*(확인|읽어|와 ?있|온 ?거|열어|켜)", t):
        to, topic = _split_message(t, r"(이메일|메일|email)\s*(으로|로)?")
        return Intent("mail", {"to": to, "topic": topic})

    # 8-3) 쇼핑 ("쿠팡에서 생수 찾아서 장바구니에 넣어줘", "생수 주문해줘") - 결제는 절대 안 누름
    if re.search(r"(장바구니|주문해|주문 좀|사고 싶어|살래|사 ?줘|구매)", t):
        m = re.search(r"(쿠팡|네이버 쇼핑|지마켓|11번가)\s*(?:에서|에)?", t)
        engine = m.group(1) if m else ""
        q = re.sub(r"(쿠팡|네이버 쇼핑|지마켓|11번가)\s*(에서|에)?", " ", t)
        q = re.sub(r"(찾아서|검색해서|골라서|골라|찾아)?\s*장바구니\s*(에|에다|에다가)?\s*(넣어|담아|추가해)?\s*(줘|줄래|봐|주세요)?", " ", q)
        q = re.sub(r"\s*(주문해 ?줘|주문해|주문 좀 해 ?줘|사고 싶어|살래|사 ?줘|구매해 ?줘|구매)\s*$", " ", q)
        q = re.sub(r"\s*(을|를|좀|하나|한 개|한개)\s*$", "", re.sub(r"\s+", " ", q).strip()).strip()
        q = re.sub(r"\s*(을|를|좀)$", "", q).strip()
        if q:
            return Intent("shop", {"query": q, "engine": engine})

    # 9) 유튜브 (뮤직은 사이트로)
    if _has(t, "유튜브", "유투브", "youtube") and not _has(t, "유튜브 뮤직", "유튜브뮤직"):
        play = bool(re.search(r"(틀어|재생|플레이|들려|보여|켜 ?줘|켜줘|켜)\s*(줘|줄래|봐|주세요)?\s*$", t))
        q = re.sub(r"(크롬|인터넷)\s*(에서|으로|로)?\s*", " ", t)
        q = re.sub(r"(유튜브|유투브|youtube)\s*(앱|어플)?\s*(에서|에|로|으로)?(?=\s|$)", " ", q)
        q, _ = _strip_verbs(q.strip(), _OPEN_VERBS + ["틀어 봐", "틀어봐", "켜 봐", "켜봐", "검색해 줘", "검색해줘", "검색해", "검색", "찾아 줘",
                                                     "찾아줘", "찾아", "보여줘", "보고 싶어", "보자", "볼래",
                                                     "틀어 줄래", "틀어줄래", "줄래"])
        q = re.sub(r"\s*(검색|영상|동영상)$", "", q.strip())
        vague = bool(re.search(r"\s(해 ?줘|해 ?줄래|해 ?봐|해)$", q))
        q = re.sub(r"\s(해 ?줘|해 ?줄래|해 ?봐|해)$", "", q)
        q = re.sub(r"\s*(을|를|좀)$", "", _strip_filler(q)).strip()
        # '유튜브 앱에서 님도 하셈 부거 나옴 틀어 줘' — 제목이 있고 틀라는 말이면 (앱 창에서) 바로 틀기
        titled = bool(q) and play and not re.search(
            r"(^|\s)(창|앱|어플|거|것|그거|저거|이거)(\s|$)|(재생\s*중|틀어\s*놓은|켜\s*놓은|말이야|말고|달라고|라니까|했는데|위로|아래로|앞으로)", q + " " + t)
        if titled:
            return Intent("youtube", {"query": q, "play": True})   # 유튜브 앱이 깔려 있으면 앱 창에서 열림
        # '창 말고 유튜브 앱', '지금 재생 중인 유튜브 말이야', '유튜브 앱 창 위로' — 검색이 아니라 떠 있는 유튜브 창 얘기
        if not re.search(r"(검색|찾아)", t) and (
                re.search(r"(유튜브|유투브|youtube)\s*(앱|어플)", t)
                or re.search(r"(^|\s)(창|앱|어플)(\s|$|을|를|이|가|은|는|으로|로)", q)
                or re.search(r"(재생\s*중인|틀어\s*놓은|켜\s*놓은|켜져\s*있는|열려\s*있는|보던|보고\s*있던|말이야|말고|달라고|라니까|위로|아래로|앞으로|내려가|올려|가려|뒤에)", t)):
            return Intent("switch_window", {"name": "유튜브", "front": True})
        if q and re.search(r"(검색|찾아)", t):
            play = False  # '검색해줘'는 결과 목록만
        # '유튜브 ○○ 해줘'처럼 찾으라는 건지 분명하지 않으면 바로 검색하지 않고 되물음
        ask = bool(q) and vague and not play and not re.search(r"(검색|찾아|보여|보고 싶|볼래|보자|틀어|재생|들려|켜)", t)
        params = {"query": q or None, "play": bool(q) and play}
        if ask:
            params["ask"] = True
        return Intent("youtube", params)

    # 9-1) 사이트에서 검색 ("쿠팡에서 생수 검색해줘", "나무위키에서 ○○ 찾아줘")
    m = re.search(r"^(쿠팡|나무위키|네이버 지도|지도|구글 지도|다음|네이버 쇼핑|지마켓|11번가|위키백과|위키피디아)\s*(?:에서|에)\s*(.+?)\s*"
                  r"(?:검색해 ?줘|검색해|검색 좀|검색|찾아 ?줘|찾아 ?봐|찾아|보여 ?줘|알려 ?줘)?$", t)
    if m and m.group(2).strip():
        q = _strip_filler(m.group(2))
        q = re.sub(r"\s*(을|를|좀)$", "", q).strip()
        if q and m.group(1) in ("쿠팡", "네이버 쇼핑", "지마켓", "11번가"):
            return Intent("shop", {"query": q, "engine": m.group(1)})
        if q:
            return Intent("search", {"query": q, "engine": m.group(1)})

    # 9-2) 웹 주소 ("naver.com 열어줘")
    m = re.search(r"([a-z0-9-]+(?:\s[a-z0-9-]+)*\s(?:com|net|org|kr|co kr|io|ai|app|dev|me|tv))\s*(?:열어|켜|들어가|접속)", t)
    if m:
        return Intent("open_site", {"name": m.group(1), "url": "https://" + m.group(1).replace(" ", ".")})

    # 10) 웹 검색
    t2 = re.sub(r"^(크롬|인터넷|웹|브라우저|엣지)\s*(에서|으로|로)?\s+", "", t)
    m = re.search(r"(?:(구글|네이버)\s*(?:에서|에|으로|로)?\s*)?(.+?)\s*"
                  r"(?:검색해 ?줘|검색해 ?봐|검색해 ?주세요|검색해|검색 좀 해 ?줘|검색 좀|찾아 ?봐|인터넷에서 찾아 ?줘|검색)$", t2)
    if m and m.group(2).strip():
        engine = "naver" if m.group(1) == "네이버" else "google"
        q = re.sub(r"\s*(을|를)$", "", _strip_filler(m.group(2))).strip()
        if q:
            return Intent("search", {"query": q, "engine": engine})

    # 장소 찾기 ('강남역 맛집 찾아 줘', '근처 약국 찾아 줘') — 국내 장소는 네이버가 잘 나옴
    m = re.fullmatch(r"(.*?(?:맛집|카페|식당|밥집|술집|빵집|병원|약국|주차장|편의점|미용실|헬스장|숙소|호텔|펜션|PC방|피시방|노래방|가볼\s*만한\s*곳|갈\s*만한\s*곳))"
                     r"\s*(?:좀\s*)?(?:찾아\s*(?:줘|줄래|봐|주세요)?|알아봐\s*(?:줘|줄래)?|(추천해|알려)\s*(?:줘|줄래)?)", t)
    if m and m.group(2) and m.group(1).strip():   # '추천해 줘'·'알려 줘'는 찾아서 말로 대답
        return Intent("web_answer", {"query": raw.strip(" ?")})
    if m and m.group(1).strip():
        eng = "google" if m.group(1).startswith("구글") else "naver"
        q = re.sub(r"^(네이버|구글)\s*(에서|에|으로|로)?\s*", "", m.group(1).strip())
        return Intent("search", {"query": re.sub(r"\s*(을|를|좀)$", "", q), "engine": eng})

    m = re.fullmatch(r"(네이버|구글)\s*(에서|에)\s*(.+?)\s*(좀\s*)?(찾아 ?줘|찾아 ?줄래|찾아|알아봐 ?줘|알아봐)", t)
    if m:
        return Intent("search", {"query": m.group(3), "engine": "naver" if m.group(1) == "네이버" else "google"})

    # 11) 시간/날짜
    if (re.search(r"(지금\s*)?몇\s*시(야|에요|예요|지|니|냐)?$", t) or _has(t, "시간 알려", "현재 시간")) \
            and not _PLAN_TIME.search(t):
        return Intent("time")
    da = date_answer(t)
    if da:
        return Intent("calc", {"say": da})
    if _has(t, "며칠", "몇 월 며칠", "무슨 요일", "오늘 날짜"):
        return Intent("date")

    # 11-1) 지금 바뀌는 사실 묻기 (날씨·시세·경기 결과·뉴스) -> 검색해서 대답
    if is_live_question(t):
        return Intent("web_answer", {"query": raw.strip(" ?")})

    # 12) 게임/프로그램 켜기
    obj, had_verb = _strip_verbs(t, _OPEN_VERBS)
    if had_verb:
        obj = _strip_filler(obj)
        obj = re.sub(r"\s*(을|를)$", "", obj)
        if obj in ("게임", "겜", "게임 하나", "게임 좀"):
            return Intent("game_choose")
        obj = re.sub(r"\s*(게임|프로그램|앱|어플)$", "", obj).strip()
        obj = re.sub(r"\s*(사이트|홈페이지|웹사이트)$", "", obj).strip()
        if obj:
            from actions import site_url, looks_like_app
            url = site_url(obj)
            if url and not looks_like_app(obj):
                return Intent("open_site", {"name": obj, "url": url})
            return Intent("open_app", {"name": obj})

    return Intent("chat", {"text": raw})


# ---------------------------------------------------------------- 섞어서 판단: 규칙으로 바로 할지, AI 에게 맡길지
# 문장 전체가 짧고 명령과 딱 맞을 때만 규칙대로 바로 함 (빠름).
# 키워드만 일부 맞는 긴 문장, 앞 대화를 가리키는 말, '말고·말이야' 같은 말이 있으면 AI 가 앞 대화와
# 열린 창 목록을 보고 판단함.
SURE_KINDS = {"empty", "wake_only", "calc", "time", "help", "memo_read", "memo_add", "undo", "again", "more",
              "thanks", "hush", "repeat", "reminder", "reminder_cancel", "reminder_extend", "reminder_again", "reminder_move", "power", "recycle_empty", "talk_style",
              "clipboard_read", "now_playing", "image_close"}
# 앞에 한 말을 가리키는 게 원래 일인 명령: "아까/그거" 는 괜찮지만 길거나 따지는 말이면 AI 에게
REF_OK = {"recall", "open_recent_download", "screen_ask", "clipboard_ask"}
# 고쳐 말하기·답답함·이미 열린 걸 가리키는 말 -> 언제나 AI
_META = re.compile(r"(말고|말이야|말이라고|아니라|아니고|아니야|라니까|달라고|하라고|해 ?달라니까|했잖아|있잖아|그러니까|"
                   r"근데|그게|이해|있는 ?거|있던|재생 ?중인|틀어 ?놓은|켜 ?놓은|떠 ?있|열려 ?있|켜져 ?있|"
                   r"그 창|그 앱|왜 |어떻게|뭐야|뭔데|\?)")
# '이거 꺼줘'처럼 짧으면 규칙이 맨 앞 창으로 알아서 함. 길면 AI
_REF = re.compile(r"(아까|방금|그거|그것|이거|이것|저거|저것|거기)")
_ODD_QUERY = re.compile(r"(창|앱|어플|말|거$|것$|있는|위로|아래로|앞으로|올려|내려|달라|이해|찾아서|해서|하고|틀어서|켜서)")


def is_sure(text: str, intent: Intent, max_words: int = 5, max_chars: int = 22) -> bool:
    """규칙이 고른 일을 AI 확인 없이 바로 해도 될 만큼 분명한지."""
    k, p = intent.kind, intent.params
    if k in SURE_KINDS:
        return True
    if k == "chat":
        return False
    t = normalize(text)
    if _META.search(text) or _META.search(t):
        return False
    if _REF.search(t) and len(t.split()) > 3 and k not in REF_OK:
        return False
    if k == "multi":
        return all(is_sure(s[2], Intent(s[0], s[1]), max_words, max_chars) for s in p.get("steps", []))
    words = t.split()
    if len(words) > max_words or len(t.replace(" ", "")) > max_chars:
        return False
    for key in ("query", "name", "text"):
        v = str(p.get(key) or "")
        if v and _ODD_QUERY.search(v) and k not in ("type_text", "switch_window"):
            return False
    return True
