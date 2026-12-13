"""키 없이 쓰는 빠른 찾아보기: 뉴스(구글 뉴스 RSS), 위키백과 요약, 위키미디어 사진.

AI 가 직접 웹 검색을 하면 30초 넘게 걸릴 때가 있어서, 먼저 여기서 2~3초 안에 자료를 모아
AI 에게 같이 넘깁니다. 실패하면 조용히 빈 결과를 돌려줍니다 (대답은 그래도 이어짐).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

log = logging.getLogger("lookup")
UA = "ClaudeVoice/2026 (Windows voice assistant)"
MAX_IMG = 3_000_000


def _get(url: str, timeout: float = 3.0, limit: int = 2_000_000) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (https 고정 주소)
        return r.read(limit + 1)[:limit]


def _json(url: str, timeout: float = 3.0) -> dict:
    return json.loads(_get(url, timeout).decode("utf-8", "ignore"))


# ---------------------------------------------------------------- 뉴스
def news(query: str, n: int = 5, timeout: float = 3.0) -> list[dict]:
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": query, "hl": "ko", "gl": "KR", "ceid": "KR:ko"})
    try:
        root = ET.fromstring(_get(url, timeout))
    except Exception as e:  # noqa: BLE001
        log.info("뉴스 실패: %s", e)
        return []
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        out.append({"title": title, "date": (it.findtext("pubDate") or "").strip(),
                    "source": (it.findtext("source") or "").strip()})
        if len(out) >= n:
            break
    return out


# ---------------------------------------------------------------- 위키백과
def wiki_titles(query: str, n: int = 2, lang: str = "ko", timeout: float = 3.0) -> list[str]:
    url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "list": "search", "srsearch": query, "srlimit": n, "format": "json"})
    try:
        return [h["title"] for h in _json(url, timeout).get("query", {}).get("search", [])]
    except Exception as e:  # noqa: BLE001
        log.info("위키 검색 실패: %s", e)
        return []


def wiki_summary(title: str, lang: str = "ko", timeout: float = 3.0) -> dict:
    url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_"))
    try:
        d = _json(url, timeout)
    except Exception as e:  # noqa: BLE001
        log.info("위키 요약 실패: %s", e)
        return {}
    return {"title": d.get("title", title), "extract": d.get("extract", ""),
            "image": ((d.get("originalimage") or d.get("thumbnail")) or {}).get("source", ""),
            "page": ((d.get("content_urls") or {}).get("desktop") or {}).get("page", "")}


# ---------------------------------------------------------------- 날씨·시세 (키 없이, 숫자로 정확하게)
WMO = {0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림", 45: "안개", 48: "안개", 51: "약한 이슬비", 53: "이슬비",
       55: "강한 이슬비", 61: "약한 비", 63: "비", 65: "강한 비", 66: "어는 비", 67: "어는 비", 71: "약한 눈", 73: "눈",
       75: "많은 눈", 77: "싸락눈", 80: "소나기", 81: "소나기", 82: "강한 소나기", 85: "눈 소나기", 86: "강한 눈 소나기",
       95: "뇌우", 96: "우박 뇌우", 99: "우박 뇌우"}
CITIES = ("서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "수원", "성남", "고양", "용인", "창원", "청주",
          "전주", "천안", "제주", "포항", "김해", "안산", "안양", "남양주", "화성", "평택", "의정부", "파주", "시흥", "김포",
          "강릉", "춘천", "원주", "여수", "순천", "목포", "경주", "구미", "진주", "도쿄", "오사카", "뉴욕", "파리", "런던",
          "방콕", "다낭", "하노이", "싱가포르", "홍콩", "타이베이", "후쿠오카", "삿포로", "괌", "하와이", "세부", "베이징", "상하이")
COINS = {"비트코인": "BTC", "비트 코인": "BTC", "이더리움": "ETH", "리플": "XRP", "솔라나": "SOL", "도지": "DOGE",
         "도지코인": "DOGE", "에이다": "ADA"}
FX = {"달러": "USD", "엔화": "JPY", "엔": "JPY", "유로": "EUR", "위안": "CNY", "파운드": "GBP"}


def _city(query: str, default: str) -> str:
    for c in CITIES:
        if c in query:
            return c
    return default


def weather(city: str, timeout: float = 3.0) -> str:
    try:
        g = _json("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
            {"name": city, "count": 1, "language": "ko"}), timeout)
        r = (g.get("results") or [None])[0]
        if not r:
            return ""
        d = _json("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
            "latitude": r["latitude"], "longitude": r["longitude"], "timezone": "auto", "forecast_days": 2,
            "current": "temperature_2m,apparent_temperature,weather_code,precipitation,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"}), timeout)
    except Exception as e:  # noqa: BLE001
        log.info("날씨 실패: %s", e)
        return ""
    c, dl = d.get("current") or {}, d.get("daily") or {}

    def day(i):
        try:
            return (f"{WMO.get(dl['weather_code'][i], '')}, 최저 {dl['temperature_2m_min'][i]:.0f}도 최고 "
                    f"{dl['temperature_2m_max'][i]:.0f}도, 비 올 확률 {dl['precipitation_probability_max'][i]}%")
        except (KeyError, IndexError, TypeError):
            return ""
    now = ""
    if c:
        now = (f"지금 {WMO.get(c.get('weather_code'), '')} {c.get('temperature_2m', '?'):.0f}도"
               f"(체감 {c.get('apparent_temperature', 0):.0f}도), 바람 {c.get('wind_speed_10m', 0):.0f}km/h")
    return f"[{r.get('name', city)} 날씨, Open-Meteo] {now}. 오늘: {day(0)}. 내일: {day(1)}."


def coin_price(sym: str, timeout: float = 3.0) -> str:
    try:
        d = _json(f"https://api.upbit.com/v1/ticker?markets=KRW-{sym}", timeout)[0]
    except Exception as e:  # noqa: BLE001
        log.info("코인 시세 실패: %s", e)
        return ""
    return (f"[{sym} 업비트 원화 시세] {d['trade_price']:,.0f}원, 24시간 변동 "
            f"{d.get('signed_change_rate', 0) * 100:+.2f}%")


def fx_rate(cur: str, timeout: float = 3.0) -> str:
    try:
        d = _json(f"https://open.er-api.com/v6/latest/{cur}", timeout)
        krw = d["rates"]["KRW"]
    except Exception as e:  # noqa: BLE001
        log.info("환율 실패: %s", e)
        return ""
    unit = 100 if cur == "JPY" else 1
    return f"[환율, {d.get('time_last_update_utc', '')[:16]}] {unit} {cur} = {krw * unit:,.1f}원"


def facts(query: str, home_city: str = "서울", timeout: float = 3.0) -> str:
    """질문에 날씨·코인·환율이 있으면 그 숫자를 바로 가져옴."""
    out = []
    if re.search(r"(날씨|기온|온도|비\s*(와|오|올)|눈\s*(와|오|올)|우산|춥|더워|덥)", query):
        w = weather(_city(query, home_city), timeout)
        if w:
            out.append(w)
    for k, sym in COINS.items():
        if k in query:
            out.append(coin_price(sym, timeout))
            break
    if re.search(r"(환율|원 ?달러|달러|엔화|유로|위안|파운드)", query) and re.search(r"(환율|얼마|몇|원)", query):
        for k, cur in FX.items():
            if k in query:
                out.append(fx_rate(cur, timeout))
                break
        else:
            if "환율" in query:
                out.append(fx_rate("USD", timeout))
    return "\n".join(x for x in out if x)


@dataclass
class Found:
    news: list = field(default_factory=list)
    wiki: dict = field(default_factory=dict)
    facts: str = ""

    def as_text(self) -> str:
        lines = [self.facts] if self.facts else []
        if (self.wiki or {}).get("extract"):
            lines.append(f"[위키백과: {self.wiki['title']}] {self.wiki['extract'][:600]}")
        if self.news:
            lines.append("[최근 뉴스 제목]")
            lines += [f"- {x.get('title', '')} ({(x.get('date') or '')[:16]})" for x in self.news]
        return "\n".join(lines)


def lookup(query: str, budget: float = 3.0, home_city: str = "서울") -> Found:
    """뉴스와 위키(+ 날씨·시세)를 동시에, 정해진 시간 안에만."""
    f = Found()

    def do_facts():
        f.facts = facts(query, home_city, budget)

    def do_news():
        f.news = news(query, timeout=budget)

    def do_wiki():
        titles = wiki_titles(query, 1, timeout=budget)
        if titles:
            f.wiki = wiki_summary(titles[0], timeout=budget)
    ts = [threading.Thread(target=do_news, daemon=True), threading.Thread(target=do_wiki, daemon=True),
          threading.Thread(target=do_facts, daemon=True)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(budget + 0.5)
    return f


# ---------------------------------------------------------------- 사진
def image_urls(query: str, n: int = 4, timeout: float = 3.0) -> list[dict]:
    """[{"thumb": 사진 주소, "page": 설명 페이지}] 위키백과 대표 사진 + 위키미디어 공용 검색."""
    out: list[dict] = []
    seen = set()

    def add(thumb, page):
        if thumb and thumb not in seen and re.search(r"\.(jpe?g|png|webp)(/|$|\?)", thumb.lower() + "/"):
            seen.add(thumb)
            out.append({"thumb": thumb, "page": page})

    titles = wiki_titles(query, 2, timeout=timeout)
    en = ""
    if titles:
        try:
            d = _json("https://ko.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
                {"action": "query", "titles": "|".join(titles), "prop": "pageimages|langlinks",
                 "piprop": "thumbnail", "pithumbsize": 480, "lllang": "en", "format": "json"}), timeout)
            for p in (d.get("query", {}).get("pages") or {}).values():
                add((p.get("thumbnail") or {}).get("source"), "")
                if not en and p.get("langlinks"):
                    en = p["langlinks"][0].get("*", "")
        except Exception as e:  # noqa: BLE001
            log.info("위키 사진 실패: %s", e)
    try:
        d = _json("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(
            {"action": "query", "generator": "search", "gsrnamespace": 6, "gsrsearch": en or query,
             "gsrlimit": n * 2, "prop": "imageinfo", "iiprop": "url|mime", "iiurlwidth": 480,
             "format": "json"}), timeout)
        pages = sorted((d.get("query", {}).get("pages") or {}).values(), key=lambda p: p.get("index", 99))
        for p in pages:
            ii = (p.get("imageinfo") or [{}])[0]
            if ii.get("mime") in ("image/jpeg", "image/png", "image/webp"):
                add(ii.get("thumburl") or ii.get("url"), ii.get("descriptionurl", ""))
    except Exception as e:  # noqa: BLE001
        log.info("공용 사진 실패: %s", e)
    return out[:n]


def fetch_images(query: str, n: int = 3, timeout: float = 4.0) -> list[bytes]:
    out = []
    for item in image_urls(query, n + 1, timeout=timeout):
        try:
            b = _get(item["thumb"], timeout, MAX_IMG)
        except Exception as e:  # noqa: BLE001
            log.info("사진 받기 실패: %s", e)
            continue
        if len(b) < MAX_IMG:
            out.append(b)
        if len(out) >= n:
            break
    return out
