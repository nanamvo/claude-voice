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


@dataclass
class Found:
    news: list = field(default_factory=list)
    wiki: dict = field(default_factory=dict)

    def as_text(self) -> str:
        lines = []
        if (self.wiki or {}).get("extract"):
            lines.append(f"[위키백과: {self.wiki['title']}] {self.wiki['extract'][:600]}")
        if self.news:
            lines.append("[최근 뉴스 제목]")
            lines += [f"- {x.get('title', '')} ({(x.get('date') or '')[:16]})" for x in self.news]
        return "\n".join(lines)


def lookup(query: str, budget: float = 3.0) -> Found:
    """뉴스와 위키를 동시에, 정해진 시간 안에만."""
    f = Found()

    def do_news():
        f.news = news(query, timeout=budget)

    def do_wiki():
        titles = wiki_titles(query, 1, timeout=budget)
        if titles:
            f.wiki = wiki_summary(titles[0], timeout=budget)
    ts = [threading.Thread(target=do_news, daemon=True), threading.Thread(target=do_wiki, daemon=True)]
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
