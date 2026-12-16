"""날씨: Open-Meteo (키 없음, 개인 비상업 무료, 하루 1만 번 아래, 자료 CC BY 4.0 — open-meteo.com/en/terms).

서버가 직접 물어보므로 집 PC 가 꺼져 있어도 됩니다. 기본 장소는 서울 (환경 변수 CLAUDE_VOICE_PLACE 로 바꿈)."""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request

WEATHER_WORDS = re.compile(r"날씨|기온|비\s?(와|오|올|내리)|눈\s?(와|오|올|내리)|우산|더워|더울|추워|추울|덥|춥|몇\s?도|강수|"
                           r"(겉옷|패딩|외투|코트|반팔|반바지|목도리|장갑)\s*(을|를|은|는)?\s*(입|챙기|챙겨|껴|해야|필요)")
_DAY = {"오늘": 0, "내일": 1, "낼": 1, "모레": 2}
_STOP = set("오늘 내일 낼 모레 지금 이번 날씨 기온 어때 어때요 알려줘 알려 줘 비 눈 와 와? 오나 올까 우산 필요해 챙겨야 해 좀 은 는 의 몇 도 야 주말 이번주 밖 바깥 오전 오후 아침 점심 저녁 밤 우리 여기 동네".split())

# WMO 날씨 코드 → 말
_CODE = [((0,), "맑아요"), ((1, 2), "구름이 조금 있어요"), ((3,), "흐려요"), ((45, 48), "안개가 있어요"),
         ((51, 53, 55, 56, 57), "이슬비가 와요"), ((61, 63, 80, 81), "비가 와요"), ((65, 82), "비가 많이 와요"),
         ((66, 67), "얼어붙는 비가 와요"), ((71, 73, 77, 85), "눈이 와요"), ((75, 86), "눈이 많이 와요"),
         ((95, 96, 99), "천둥 번개가 쳐요")]


def code_word(code: int) -> str:
    for codes, word in _CODE:
        if code in codes:
            return word
    return "날씨가 조금 바뀌고 있어요"


def is_weather(text: str) -> bool:
    return bool(WEATHER_WORDS.search(text or ""))


_ASKING = re.compile(r"(날씨|기온|몇\s?도|우산|강수|비\s?(와|오|올)|눈\s?(와|오|올))|"
                     r"(냐|나|니|까|래|어\?|야\?|워\?|와\?|요\?|돼|되나|\?)\s*$")
_FEELING = re.compile(r"^(나|난|저|전|내가|제가)\s|죽겠|미치겠")


def asks_weather(text: str) -> bool:
    """'밖에 춥냐', '우산 챙겨야 돼', '지금 몇도야' 처럼 날씨를 묻는 말. '나 추워 죽겠다' 같은 내 느낌은 아님."""
    t = (text or "").strip()
    return is_weather(t) and bool(_ASKING.search(t)) and not _FEELING.search(t)


def which_day(text: str) -> int:
    for w, d in _DAY.items():
        if w in text:
            return d
    return 0


def place_in(text: str) -> str:
    """'부산 날씨', '제주도 내일 몇 도야' → 부산, 제주도. 장소 말이 없으면 ""."""
    for tok in re.findall(r"[가-힣A-Za-z]+", text or ""):
        w = re.sub(r"(은|는|에서|에|의|쪽)$", "", tok)
        if len(w) < 2 or w in _STOP or w in _DAY or WEATHER_WORDS.search(tok):
            continue
        if re.search(r"(어|아|야|요|해|까|니|지|줘|와|나|래|데|냐)$", w):
            continue
        return w
    return ""


def _get(url: str, timeout: float = 6.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "claude-voice-server"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def locate(name: str, get=_get) -> tuple[float, float, str] | None:
    q = urllib.parse.urlencode({"name": name, "count": 1, "language": "ko", "format": "json"})
    res = (get("https://geocoding-api.open-meteo.com/v1/search?" + q).get("results") or [])
    if not res:
        return None
    r = res[0]
    return float(r["latitude"]), float(r["longitude"]), str(r.get("name") or name)


def answer(text: str, get=_get) -> str:
    place = place_in(text)
    home = os.environ.get("CLAUDE_VOICE_PLACE", "서울")
    loc = locate(place or home, get) if (place or home != "서울") else None
    if place and not loc:
        return f"'{place}'이라는 곳을 못 찾았어요."
    lat, lon, name = loc or (37.5665, 126.978, "서울")
    q = urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "timezone": "Asia/Seoul", "forecast_days": 3,
        "current": "temperature_2m,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
    w = get("https://api.open-meteo.com/v1/forecast?" + q)
    d = which_day(text)
    daily = w["daily"]
    hi, lo = round(daily["temperature_2m_max"][d]), round(daily["temperature_2m_min"][d])
    rain = daily.get("precipitation_probability_max", [None] * 3)[d]
    word = code_word(int(daily["weather_code"][d]))
    day = ["오늘", "내일", "모레"][d]
    if d == 0 and w.get("current"):
        now = round(w["current"]["temperature_2m"])
        line = f"{name}은 지금 {now}도이고 {code_word(int(w['current']['weather_code']))}. 오늘은 최고 {hi}도, 최저 {lo}도예요."
    else:
        line = f"{name} {day}은 {word}. 최고 {hi}도, 최저 {lo}도예요."
    if rain is not None:
        if rain >= 60:
            line += f" 비 올 확률이 {rain}%라 우산을 챙기세요."
        elif rain >= 30:
            line += f" 비 올 확률은 {rain}%예요."
        elif "우산" in text or "비" in text:
            line += " 비 소식은 거의 없어요."
    return line
