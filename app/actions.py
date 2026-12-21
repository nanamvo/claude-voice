"""윈도우에서 실제로 일을 하는 부분: 앱 켜기, 키 누르기, 볼륨, 종료 등.

윈도우가 아닌 곳(테스트 환경)에서는 실제 동작 대신 기록만 남깁니다.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
import urllib.parse
import re
import webbrowser
from pathlib import Path

from text_utils import normalize, similarity

log = logging.getLogger("actions")
IS_WIN = sys.platform == "win32"

# 테스트에서 실제 동작 대신 들여다볼 수 있도록 기록
performed: list[tuple] = []


def _record(*item):
    performed.append(item)
    log.info("action: %s", item)


# ---------------------------------------------------------------- 웹

def open_url(url: str) -> None:
    _record("open_url", url)
    if IS_WIN:
        os.startfile(url)  # 기본 브라우저
    elif os.environ.get("CLAUDE_VOICE_DRYRUN") != "1":
        webbrowser.open(url)


def _yt_fetch(query: str, timeout: float) -> str:
    import urllib.request
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "ko-KR,ko;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(1_500_000).decode("utf-8", "ignore")


def parse_youtube_channels(html: str, limit: int = 12) -> list[str]:
    """검색 결과 페이지 글자에서 채널 이름 목록 (받아쓰기가 이름을 틀렸을 때 맞추는 데 씀). 아무것도 실행하지 않음."""
    import json as _json
    out: list[str] = []
    for m in re.finditer(r'"(?:ownerText|longBylineText|shortBylineText)":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', html or ""):
        try:
            name = _json.loads('"' + m.group(1) + '"')
        except ValueError:
            name = m.group(1)
        name = " ".join(name.split())
        if name and name not in out and len(name) <= 30:
            out.append(name)
        if len(out) >= limit:
            break
    return out


def parse_youtube_results(html: str, limit: int = 8) -> list[tuple[str, str]]:
    """검색 결과 페이지 글자에서 (영상 id, 제목) 목록. 아무것도 실행하지 않음."""
    import json as _json
    out: list[tuple[str, str]] = []
    for m in re.finditer(r'"videoRenderer":\{"videoId":"([\w-]{11})"', html):
        vid = m.group(1)
        if any(v == vid for v, _ in out):
            continue
        chunk = html[m.end(): m.end() + 4000]
        t = re.search(r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', chunk) or \
            re.search(r'"title":\{"simpleText":"((?:[^"\\]|\\.)*)"', chunk)
        title = ""
        if t:
            try:
                title = _json.loads('"' + t.group(1) + '"')
            except ValueError:
                title = t.group(1)
        out.append((vid, title))
        if len(out) >= limit:
            break
    return out


def title_score(query: str, title: str) -> float:
    """말한 제목이 영상 제목과 얼마나 비슷한지 (받아쓰기가 조금 틀려도: 제목 안 비슷한 부분을 찾음)."""
    from text_utils import sound_key
    q = sound_key(query)
    t = sound_key(title)
    if not q or not t:
        return 0.0
    if q in t:
        return 1.0
    n = len(q)
    best = similarity(q, t)
    for i in range(0, max(1, len(t) - n + 1)):
        for w in (n - 1, n, n + 1):
            if w > 0 and i + w <= len(t):
                best = max(best, similarity(q, t[i:i + w]))
    return best


def youtube_title_of(window_title: str) -> str:
    """창 제목에서 영상 제목만 ('제목 - YouTube - Chrome' -> '제목'). 아직 영상이 안 뜬 창이면 ""."""
    t = re.sub(r"^\(\d+\)\s*", "", window_title or "")
    t = re.sub(r"\s*[-–]\s*YouTube\b.*$", "", t, flags=re.I).strip()
    return "" if t.lower() in ("", "youtube") else t


def pick_youtube_video(query: str, results: list[tuple[str, str]], hints: list[str] | None = None) -> str | None:
    """검색 결과에서 말한 제목(과 화면에 보이던 제목)에 가장 맞는 영상 id. 첫 번째를 무조건 고르지 않음."""
    if not results:
        return None
    wants = [query] + [h for h in (hints or []) if h]
    scored = []
    for rank, (vid, title) in enumerate(results):
        sc = max(title_score(w, title) for w in wants) - 0.02 * rank   # 비슷하면 위쪽 결과
        scored.append((sc, rank, vid, title))
    scored.sort(key=lambda x: (-x[0], x[1]))
    global last_candidates
    last_candidates = [(v, t) for _, _, v, t in scored[:5]]
    sc, rank, vid, title = scored[0]
    if rank:
        log.info("유튜브: 첫 결과 대신 %d번째를 고름 (%.2f) %r", rank + 1, sc, title)
    return vid


def search_variants(query: str) -> list[str]:
    """찾을 말 목록: 원래 말 + (다르면) 소리 나는 대로 바꾼 말을 낱말 사이 띄어 쓴 것."""
    from text_utils import liaison
    out = [query]
    words = []
    for w in query.split():
        words.append(liaison(w))
    v = " ".join(words)
    if v != query:
        out.append(v)
    # 낱말 경계를 넘는 경우도 ('북어 나옴' 처럼 띄어 받아쓴 것)
    v2 = liaison(query)
    if all(v2 != o.replace(" ", "") for o in out):
        out.append(v2)
    return out[:3]


def first_youtube_video(query: str, timeout: float = 1.5, hints: list[str] | None = None) -> str | None:
    """유튜브 검색 결과 중 말한 제목에 가장 맞는 영상 주소. 페이지 글자만 읽음. 실패하면 None."""
    if os.environ.get("CLAUDE_VOICE_DRYRUN") == "1":
        return None
    # 받아쓰기가 같은 소리의 다른 글자로 적었을 수 있어서('북어나옴' = '부거나옴') 소리 나는 대로 바꾼 말로도 같이 찾음
    queries = search_variants(query)
    pages: dict[str, str] = {}

    def _get(q: str) -> None:
        try:
            pages[q] = _yt_fetch(q, timeout)
        except Exception:  # noqa: BLE001
            pass
    import threading as _th
    ths = [_th.Thread(target=_get, args=(q,), daemon=True) for q in queries]
    for th in ths:
        th.start()
    for th in ths:
        th.join(timeout + 0.3)
    results: list[tuple[str, str]] = []
    for q in queries:   # 원래 말 결과가 앞
        for r in parse_youtube_results(pages.get(q, "")):
            if all(r[0] != v for v, _ in results):
                results.append(r)
    global last_channels
    chans: list[str] = []
    for q in queries:
        for c in parse_youtube_channels(pages.get(q, "")):
            if c not in chans:
                chans.append(c)
    last_channels = chans[:15]
    vid = pick_youtube_video(query, results, hints)
    html = pages.get(query, "")
    if not vid:
        m = re.search(r'"videoId":"([\w-]{11})"', html)
        vid = m.group(1) if m else None
    return "https://www.youtube.com/watch?v=" + vid if vid else None


last_video = ""   # 마지막으로 바로 튼 영상 주소 (최근 기록용)
last_candidates: list[tuple[str, str]] = []
last_channels: list[str] = []   # 마지막 검색에서 본 채널 이름 (이름 단어장용)
last_open_mode = ""   # 마지막 유튜브 열기 방식: tab(있던 탭) / app_search(있던 앱 창에서 검색) / focus / new
reuse_youtube_window = True   # 유튜브 창이 이미 있으면 새 창을 열지 않고 그 창에서 (지훈 2026-12-16: 영상이 2개씩 뜸)
on_app_search = None   # 앱 창에서 검색했을 때 제목을 눌러 줄 함수 (비서가 넣음)   # 마지막 검색에서 맞는 순서로 고른 (영상 id, 제목) — '다음 후보'용
prefer_youtube_app = True   # 설치된 '유튜브 앱'(크롬/엣지 앱 창)이 있으면 거기서 틀기 (지훈 2026-12-14)
_yt_app: list | None = None
_yt_app_checked = 0.0


def _read_lnk(path: str) -> tuple[str, str]:
    """바로가기(.lnk)의 대상과 인수. 경로는 환경 변수로 넘김 (명령으로 바뀌지 않게)."""
    import subprocess
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $s=(New-Object -ComObject WScript.Shell)"
          ".CreateShortcut($env:CV_LNK); Write-Output $s.TargetPath; Write-Output $s.Arguments")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                       timeout=8, env=dict(os.environ, CV_LNK=path), creationflags=0x08000000)
    lines = r.stdout.decode("utf-8", "replace").splitlines() + ["", ""]
    return lines[0].strip(), lines[1].strip()


def parse_app_shortcut(target: str, args: str) -> list | None:
    """크롬/엣지 '앱으로 설치'한 바로가기면 실행 명령 목록, 아니면 None."""
    exe = re.split(r"[\\/]", target)[-1].lower()
    if exe not in ("chrome_proxy.exe", "chrome.exe", "msedge_proxy.exe", "msedge.exe"):
        return None
    if not re.search(r"--app-id=[a-p]{32}\b", args):
        return None
    parts = [m.group(1) + m.group(2).strip('"') for m in re.finditer(r'(--(?:profile-directory|app-id)=)("[^"]*"|\S+)', args)]
    return [target] + parts


def youtube_app_cmd(refresh_sec: float = 600) -> list | None:
    """시작 메뉴·바탕 화면의 'YouTube' 앱 바로가기 (크롬/엣지 앱). 없으면 None."""
    global _yt_app, _yt_app_checked
    if not IS_WIN:
        return None
    if time.time() - _yt_app_checked < refresh_sec:
        return _yt_app
    _yt_app_checked = time.time()
    found = None
    try:
        import app_finder
        for e in app_finder.scan_shortcuts():
            if e.name.replace(" ", "").lower() in ("youtube", "유튜브") and e.target.lower().endswith(".lnk"):
                cmd = parse_app_shortcut(*_read_lnk(e.target))
                if cmd:
                    found = cmd
                    break
    except Exception as ex:  # noqa: BLE001
        log.info("유튜브 앱 찾기 실패: %s", ex)
    _yt_app = found
    return found


def _title_for(url: str) -> str:
    vid = re.search(r"[?&]v=([\w-]{11})", url)
    if vid:
        for v, t in last_candidates:
            if v == vid.group(1):
                return t
        return ""
    q = re.search(r"[?&]search_query=([^&]+)", url)
    return urllib.parse.unquote_plus(q.group(1)) if q else ""


def _reuse_youtube(url: str, title: str = "") -> bool:
    """이미 떠 있는 유튜브 창에서 엶 (새 창을 또 열지 않음). 했으면 True.
    크롬 탭이면 주소창에 주소를, 앱 창(주소창 없음)이면 유튜브 검색칸('/')에 제목을 넣고 결과에서 그 제목을 누름."""
    global last_open_mode
    try:
        import winctl
        w = winctl.youtube_window()
    except Exception:  # noqa: BLE001
        return False
    if not w:
        return False
    import winctl
    winctl.focus(w)
    time.sleep(0.2)
    is_home = bool(re.match(r"^https://www\.youtube\.com/?$", url))
    if is_home:
        last_open_mode = "focus"
        _record("yt_reuse_focus", w.title)
        return True
    if winctl._BROWSER_TAIL.search(w.title):
        last_open_mode = "tab"
        _record("yt_reuse_tab", w.title, url)
        hotkey("ctrl", "l")
        time.sleep(0.1)
        type_text(url)
        press("enter")
        return True
    text = (title or _title_for(url)).strip()
    if not text:
        return False
    last_open_mode = "app_search"
    _record("yt_reuse_search", w.title, text)
    press("esc")          # 전체 화면이면 풂 (아니면 아무 일 없음)
    time.sleep(0.1)
    press("/")            # 유튜브 단축키: 검색칸으로
    time.sleep(0.25)
    hotkey("ctrl", "a")
    type_text(text[:100])
    press("enter")
    if on_app_search and "v=" in url:
        try:
            on_app_search(text, w)
        except Exception:  # noqa: BLE001
            log.exception("검색 결과에서 제목 누르기 실패")
    return True


def open_youtube(url: str, title: str = "") -> None:
    """유튜브 주소를 엶. 유튜브 창이 이미 있으면 그 창에서 (새 창 안 만듦).
    없으면 유튜브 앱 창에서 (앱이 없거나 실패하면 기본 브라우저)."""
    global last_open_mode
    if reuse_youtube_window and re.match(r"^https://www\.youtube\.com/", url) and _reuse_youtube(url, title):
        return
    last_open_mode = "new"
    cmd = youtube_app_cmd() if prefer_youtube_app else None
    if cmd and re.match(r"^https://www\.youtube\.com/", url):
        _record("open_youtube_app", url)
        try:
            import subprocess
            subprocess.Popen(cmd + [f"--app-launch-url-for-shortcuts-menu-item={url}"], creationflags=0x08000000)
            return
        except OSError as ex:
            log.info("유튜브 앱으로 열기 실패, 브라우저로: %s", ex)
    open_url(url)


_YT_DROP = {"클로드", "유튜브", "유투브", "youtube", "앱", "창", "화면", "보고", "거", "것", "그", "저", "저거", "그거",
            "영상", "동영상", "좀", "틀어", "틀어줘", "틀어줄래", "틀어달라고", "줘", "재생", "재생해줘", "해줘",
            "켜", "켜줘", "주세요", "달라고", "제목", "이거", "에서", "앱에서", "유튜브에서", "유튜브앱에서"}
_YT_TAIL = ("에서", "으로", "를", "을", "로")


def spoken_title(text: str) -> str:
    """사람이 실제로 한 말에서 영상 제목 부분만 (AI 가 검색어를 바꿔 버려도 원래 말과도 비교하려고)."""
    out = []
    for w in normalize(text or "").split():
        if w in _YT_DROP:
            continue
        if w.startswith(("유튜브", "유투브")) or w.startswith("틀어"):
            continue
        out.append(w)
    if out:
        for tail in _YT_TAIL:      # 마지막 말 '…영상을' 같은 조사만 떼기
            if out[-1].endswith(tail) and len(out[-1]) > len(tail) + 1:
                out[-1] = out[-1][: -len(tail)]
                break
    return " ".join(out).strip()


def youtube(query: str | None = None, play: bool = False, hints: list[str] | None = None) -> bool:
    """play=True 면 말한 제목과 가장 맞는 영상을 바로 틈. 바로 틀었으면 True."""
    global last_video
    if query and play:
        video = first_youtube_video(query, hints=hints)
        if video:
            last_video = video
            open_youtube(video)
            return True
    if query:
        open_youtube("https://www.youtube.com/results?search_query=" + urllib.parse.quote(query))
    else:
        open_youtube("https://www.youtube.com/")
    return False


SEARCH_URLS = {
    "google": "https://www.google.com/search?q={}",
    "naver": "https://search.naver.com/search.naver?query={}",
    "다음": "https://search.daum.net/search?q={}",
    "쿠팡": "https://www.coupang.com/np/search?q={}",
    "나무위키": "https://namu.wiki/Search?q={}",
    "위키백과": "https://ko.wikipedia.org/w/index.php?search={}",
    "위키피디아": "https://ko.wikipedia.org/w/index.php?search={}",
    "지도": "https://map.naver.com/p/search/{}",
    "네이버 지도": "https://map.naver.com/p/search/{}",
    "구글 지도": "https://www.google.com/maps/search/{}",
    "네이버 쇼핑": "https://search.shopping.naver.com/search/all?query={}",
    "지마켓": "https://www.gmarket.co.kr/n/search?keyword={}",
    "11번가": "https://search.11st.co.kr/Search.tmall?kwd={}",
}


def web_search(query: str, engine: str = "google") -> None:
    tpl = SEARCH_URLS.get(engine, SEARCH_URLS["google"])
    open_url(tpl.format(urllib.parse.quote(query)))


SHOP_ENGINES = ("쿠팡", "네이버 쇼핑", "지마켓", "11번가")


def shop(query: str, engine: str = "쿠팡") -> None:
    """쇼핑몰에서 상품 검색 결과를 엽니다. 장바구니 담기와 결제는 사용자이 직접 누릅니다."""
    web_search(query, engine if engine in SHOP_ENGINES else "쿠팡")


MAIL_APPS = ("gmail", "outlook", "default")


def mail_compose_url(to: str, subject: str, body: str, app: str = "gmail") -> str:
    """받는 사람·제목·본문을 채운 메일 쓰기 화면 주소. 보내기는 사용자이 누릅니다."""
    q = urllib.parse.quote
    body = body[:5000]
    if app == "outlook":
        return f"https://outlook.office.com/mail/deeplink/compose?to={q(to)}&subject={q(subject)}&body={q(body)}"
    if app == "default":
        return f"mailto:{q(to, safe='@,')}?subject={q(subject)}&body={q(body)}"
    return f"https://mail.google.com/mail/?view=cm&fs=1&to={q(to, safe='@,')}&su={q(subject)}&body={q(body)}"


def compose_mail(to: str, subject: str, body: str, app: str = "gmail") -> str:
    url = mail_compose_url(to, subject, body, app if app in MAIL_APPS else "gmail")
    open_url(url)
    return url


def foreground_title() -> str:
    if not IS_WIN:
        return _FAKE_TITLE[0]
    import ctypes
    u = ctypes.windll.user32
    h = u.GetForegroundWindow()
    n = u.GetWindowTextLengthW(h)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(h, buf, n + 1)
    return buf.value


_FAKE_TITLE = [""]  # 시험용


def send_mail_in_browser(app: str) -> bool:
    """맨 앞 창이 Gmail/Outlook 메일 창일 때만 Ctrl+Enter(보내기 단축키)를 누릅니다. 아니면 아무것도 안 누름."""
    title = foreground_title()
    mark = {"gmail": "Gmail", "outlook": "Outlook"}.get(app)
    if not mark or mark.lower() not in title.lower():
        return False
    hotkey("ctrl", "enter")
    return True


def lookup_contact(name: str, contacts: dict | None) -> str | None:
    """설정 contacts 에서 이름으로 메일 주소 찾기 (띄어쓰기·대소문자 무시)."""
    key = (name or "").replace(" ", "").lower()
    for k, v in (contacts or {}).items():
        if isinstance(v, str) and "@" in v and k.replace(" ", "").lower() == key:
            return v.strip()
    return None


# 말로 부르는 이름 → 사이트 (설정의 "sites" 로 더 추가 가능)
SITES = {
    "네이버": "https://www.naver.com", "구글": "https://www.google.com", "다음": "https://www.daum.net",
    "지메일": "https://mail.google.com", "구글 메일": "https://mail.google.com", "네이버 메일": "https://mail.naver.com",
    "유튜브 뮤직": "https://music.youtube.com", "유튜브뮤직": "https://music.youtube.com",
    "넷플릭스": "https://www.netflix.com", "디즈니 플러스": "https://www.disneyplus.com", "티빙": "https://www.tving.com",
    "쿠팡": "https://www.coupang.com", "쿠팡 플레이": "https://www.coupangplay.com", "나무위키": "https://namu.wiki",
    "인스타": "https://www.instagram.com", "인스타그램": "https://www.instagram.com", "페이스북": "https://www.facebook.com",
    "엑스": "https://x.com", "트위터": "https://x.com", "깃허브": "https://github.com", "링크드인": "https://www.linkedin.com",
    "챗지피티": "https://chatgpt.com", "지피티": "https://chatgpt.com", "제미나이": "https://gemini.google.com",
    "그록": "https://grok.com", "파파고": "https://papago.naver.com", "번역기": "https://papago.naver.com",
    "구글 번역": "https://translate.google.com", "네이버 지도": "https://map.naver.com", "지도": "https://map.naver.com",
    "구글 지도": "https://www.google.com/maps", "카카오맵": "https://map.kakao.com", "치지직": "https://chzzk.naver.com",
    "숲": "https://www.sooplive.co.kr", "아프리카": "https://www.sooplive.co.kr", "트위치": "https://www.twitch.tv",
    "구글 드라이브": "https://drive.google.com", "드라이브": "https://drive.google.com",
    "구글 캘린더": "https://calendar.google.com", "캘린더": "https://calendar.google.com", "달력": "https://calendar.google.com",
    "네이버 웹툰": "https://comic.naver.com", "웹툰": "https://comic.naver.com", "멜론": "https://www.melon.com",
    "스포티파이": "https://open.spotify.com", "디스코드": "https://discord.com/app", "노션": "https://www.notion.so",
    "피그마": "https://www.figma.com", "날씨": "https://weather.naver.com",
}
_extra_sites: dict[str, str] = {}


def set_extra_sites(sites: dict | None) -> None:
    _extra_sites.clear()
    for k, v in (sites or {}).items():
        if isinstance(v, str) and v.startswith(("https://", "http://")):
            _extra_sites[str(k).strip().lower()] = v


def site_url(name: str) -> str | None:
    n = (name or "").strip().lower()
    for table in (_extra_sites, SITES):
        if n in table:
            return table[n]
        if n.replace(" ", "") in {k.replace(" ", ""): k for k in table}:
            key = {k.replace(" ", ""): k for k in table}[n.replace(" ", "")]
            return table[key]
    return None


def looks_like_app(name: str) -> bool:
    """사이트도 있고 프로그램도 있을 수 있는 이름 (설치돼 있으면 프로그램을 먼저 켬)."""
    n = (name or "").replace(" ", "").lower()
    return n in {"넷플릭스", "스포티파이", "멜론", "디스코드", "노션", "피그마", "카톡", "카카오톡"}


# ---------------------------------------------------------------- 앱 찾기/켜기

BUILTIN_ALIASES = {
    "크롬": ["chrome", "google chrome"], "엣지": ["edge", "microsoft edge"],
    "카톡": ["kakaotalk", "카카오톡"], "카카오톡": ["kakaotalk"], "디스코드": ["discord"],
    "스팀": ["steam"], "포토샵": ["photoshop"], "일러스트": ["illustrator"], "일러스트레이터": ["illustrator"],
    "인디자인": ["indesign"], "프리미어": ["premiere"], "애프터이펙트": ["after effects"],
    "엑셀": ["excel"], "워드": ["word"], "파워포인트": ["powerpoint"], "피피티": ["powerpoint"],
    "한글": ["한글", "hwp", "hancom"], "노션": ["notion"], "슬랙": ["slack"], "줌": ["zoom"],
    "마인크래프트": ["minecraft", "curseforge"], "마크": ["minecraft", "curseforge"],
    "커스포지": ["curseforge"], "커즈포지": ["curseforge"], "울란지": ["ulanzi"],
    "브이에스코드": ["visual studio code", "code"], "비주얼 스튜디오 코드": ["visual studio code"],
    "오비에스": ["obs"], "피그마": ["figma"], "캡컷": ["capcut"], "배틀넷": ["battle.net"],
    "롤": ["league of legends", "riot client"], "리그 오브 레전드": ["league of legends"],
    "에픽": ["epic games"], "넷플릭스": ["netflix"], "스포티파이": ["spotify"], "멜론": ["melon"],
    "설정": ["settings"], "작업 관리자": ["task manager"],
}

_start_index: list[tuple[str, str]] | None = None


def _start_menu_dirs() -> list[Path]:
    dirs = []
    for env, sub in (("ProgramData", r"Microsoft\Windows\Start Menu\Programs"),
                     ("APPDATA", r"Microsoft\Windows\Start Menu\Programs")):
        base = os.environ.get(env)
        if base:
            dirs.append(Path(base) / sub)
    home = Path.home()
    for d in (home / "Desktop", home / "OneDrive" / "Desktop", home / "OneDrive" / "바탕 화면",
              Path(os.environ.get("PUBLIC", "C:/Users/Public")) / "Desktop"):
        dirs.append(d)
    return [d for d in dirs if d.exists()]


def start_menu_index(refresh: bool = False) -> list[tuple[str, str]]:
    """시작 메뉴와 바탕화면 바로가기 목록: [(이름, 경로)]."""
    global _start_index
    if _start_index is not None and not refresh:
        return _start_index
    items = []
    for d in _start_menu_dirs():
        try:
            for p in d.rglob("*"):
                if p.suffix.lower() in (".lnk", ".url", ".appref-ms"):
                    name = p.stem.lower()
                    if "uninstall" in name or "제거" in name:
                        continue
                    items.append((name, str(p)))
        except OSError:
            continue
    _start_index = items
    return items


def _exact_in_index(s: str, index: list[tuple[str, str]] | None):
    try:
        if index is None:
            import app_finder
            index = start_menu_index() + [(e.name.lower(), e.target) for e in app_finder.index()]
        for name, path in index:
            if name.replace(" ", "") == s:
                return name, path
    except Exception:  # noqa: BLE001
        pass
    return None


def find_app(spoken: str, apps: list[dict], index: list[tuple[str, str]] | None = None):
    """말한 이름으로 설정 목록 -> 시작 메뉴 순서로 찾습니다. (표시 이름, 실행 대상) 또는 None."""
    s = normalize(spoken).replace(" ", "")
    if not s:
        return None
    import app_finder
    mem = app_finder.remembered(spoken)
    if mem:
        return mem.name, mem.target
    best = None
    for app in apps:
        names = [app.get("name", "")] + list(app.get("aliases", []))
        for n in names:
            nn = normalize(n).replace(" ", "")
            if not nn:
                continue
            score = 1.0 if nn == s else similarity(nn, s)
            if score >= 0.8 and (best is None or score > best[0]):
                best = (score, app)
    if best and best[0] < 1.0:
        # 단계: 지정한 이름·별명이 '딱 맞으면' 그것, 비슷하기만 하면 시작 메뉴에 딱 맞는 이름이 있는지 먼저 봄
        # (비슷한 별명이 다른 프로그램의 정확한 이름을 가로채지 않게)
        exact = _exact_in_index(s, index)
        if exact:
            return exact
    if best:
        app = best[1]
        target = app.get("target") or ""
        if target:
            return app.get("name"), target
        # 대상이 비어 있으면 시작 메뉴에서 이름으로 찾음
        spoken = app.get("name", spoken)
        s = normalize(spoken).replace(" ", "")

    if index is None:
        # 시작 메뉴 + 스스로 찾아 둔 목록 (스팀·에픽·스토어 앱)
        index = start_menu_index() + [(e.name.lower(), e.target) for e in app_finder.index()]
    keys = {s}
    for k, vals in BUILTIN_ALIASES.items():
        if normalize(k).replace(" ", "") == s:
            keys.update(v.replace(" ", "") for v in vals)
    found = None
    for name, path in index:
        n = name.replace(" ", "")
        for k in keys:
            if not k:
                continue
            if n == k:
                score = 1.0
            elif n.startswith(k) or (len(k) >= 3 and k in n):
                score = 0.9 - 0.001 * len(n)
            else:
                score = similarity(n, k) if not k.isascii() else 0
            if score >= 0.8 and (found is None or score > found[0]):
                found = (score, name, path)
    if found:
        return found[1], found[2]
    return None


def process_running(target: str) -> bool:
    """그 프로그램(exe)이 이미 돌고 있는지. 모르면 True (같은 걸 두 번 켜지 않게 안전한 쪽)."""
    exe = os.path.basename(str(target or "").strip('"')).lower()
    if not exe.endswith(".exe"):
        return True
    if not IS_WIN:
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/NH"], capture_output=True,
                             text=True, timeout=4, creationflags=0x08000000).stdout.lower()
        return exe in out
    except Exception:  # noqa: BLE001
        return True


def launch(target: str) -> bool:
    """켜기. CurseForge 인스턴스는 바로 실행하는 공식 방법이 없어서 CurseForge 를 엽니다.
    켤 것을 못 찾으면 False."""
    if str(target or "").startswith("curseforge-instance:"):
        import app_finder
        app = app_finder.curseforge_app()
        if not app:
            _record("launch_failed", target)
            return False
        target = app.target
    _record("launch", target)
    if not IS_WIN:
        return True
    if target.lower().startswith("shell:appsfolder"):
        subprocess.Popen(["explorer.exe", target], creationflags=0x08000000)
        return True
    if "://" in target:
        os.startfile(target)
        return True
    p = Path(os.path.expandvars(target))
    if p.exists():
        os.startfile(str(p))
    else:
        # notepad.exe 처럼 경로 없이 이름만 있는 경우
        subprocess.Popen(["cmd", "/c", "start", "", target], creationflags=0x08000000)
    return True


def curseforge_play(instance: str, timeout: float = 45) -> dict:
    """CurseForge 창에서 인스턴스의 Play 버튼을 화면 자동화로 누름 (cf_play.ps1, Windows 기본 기능만 씀).
    돌려주는 값: {"ok": bool, "step": "pressed" | "no_window" | "no_instance" | "no_play_button" | ...}
    못 찾으면 화면 요소 이름 목록을 curseforge_ui.txt 에 남겨서 다음 업데이트에서 고칠 수 있게 함."""
    _record("curseforge_play", instance)
    if not IS_WIN or os.environ.get("CLAUDE_VOICE_DRYRUN") == "1":
        return {"ok": True, "step": "dryrun"}
    import json as _json
    from config import data_dir
    script = Path(__file__).with_name("cf_play.ps1")
    env = dict(os.environ, CV_INSTANCE=instance, CV_TIMEOUT=str(int(timeout)),
               CV_DUMP=str(data_dir() / "curseforge_ui.txt"))
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                             capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=timeout + 20, env=env, creationflags=0x08000000)
        line = [x for x in (out.stdout or "").splitlines() if x.strip().startswith("{")]
        res = _json.loads(line[-1]) if line else {"ok": False, "step": "no_output"}
    except Exception as e:  # noqa: BLE001
        log.exception("CurseForge Play 누르기 실패")
        res = {"ok": False, "step": f"error: {e.__class__.__name__}"}
    log.info("CurseForge Play: %s", res)
    return res


def open_path(path: str) -> None:
    _record("open_path", path)
    if IS_WIN:
        os.startfile(os.path.expandvars(path))


# ---------------------------------------------------------------- 키보드

VK = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D,
    "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "home": 0x24,
    "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27,
    "down": 0x28, "printscreen": 0x2C, "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74,
    "f6": 0x75, "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF, "media_next": 0xB0,
    "media_prev": 0xB1, "media_stop": 0xB2, "media_play_pause": 0xB3,
    ".": 0xBE, ",": 0xBC, "=": 0xBB, "plus": 0xBB, "-": 0xBD, "minus": 0xBD, "/": 0xBF, "slash": 0xBF,
}
_EXTENDED = {0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B,
             0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3}


def _vk(key: str) -> int | None:
    k = key.lower().strip()
    if k in VK:
        return VK[k]
    if len(k) == 1 and (k.isalnum()):
        return ord(k.upper())
    return None


def _key(vk: int, up: bool) -> None:
    import ctypes
    flags = (0x0002 if up else 0) | (0x0001 if vk in _EXTENDED else 0)
    ctypes.windll.user32.keybd_event(vk, 0, flags, 0)


def hotkey(*keys: str) -> None:
    codes = [_vk(k) for k in keys]
    if None in codes:
        raise ValueError(f"모르는 키: {keys}")
    _record("hotkey", tuple(keys))
    if not IS_WIN:
        return
    for c in codes:
        _key(c, False)
        time.sleep(0.02)
    for c in reversed(codes):
        _key(c, True)
        time.sleep(0.02)


def press(key: str, times: int = 1) -> None:
    for _ in range(max(1, times)):
        hotkey(key)


def type_text(text: str) -> None:
    """한글도 되도록 유니코드로 입력합니다."""
    _record("type_text", text)
    if not IS_WIN:
        return
    import ctypes
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    for ch in text:
        for flags in (0x0004, 0x0004 | 0x0002):  # KEYEVENTF_UNICODE, +KEYUP
            inp = INPUT(type=1)
            inp.ki = KEYBDINPUT(0, ord(ch), flags, 0, 0)
            ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        time.sleep(0.005)


# ---------------------------------------------------------------- 볼륨/미디어

def volume(direction: str, amount: int = 10) -> None:
    """direction: up/down/mute/set. 윈도우 볼륨 키 한 번 = 2%."""
    if direction == "mute":
        press("volume_mute")
    elif direction in ("mute_on", "mute_off"):
        # 볼륨 키를 한 번 올렸다 내리면 윈도우는 음소거가 풀림 -> 상태를 모르고도 정확히 켜고 끔
        press("volume_up")
        press("volume_down")
        if direction == "mute_on":
            press("volume_mute")
    elif direction == "up":
        press("volume_up", max(1, amount // 2))
    elif direction == "down":
        press("volume_down", max(1, amount // 2))
    elif direction == "set":
        press("volume_down", 50)
        press("volume_up", max(0, min(100, amount)) // 2)


def media(cmd: str) -> None:
    press({"play_pause": "media_play_pause", "next": "media_next",
           "prev": "media_prev", "stop": "media_stop"}[cmd])


# ---------------------------------------------------------------- 전원

_sleep_timer = None


def power(cmd: str, delay: int = 0) -> None:
    """shutdown/restart/sleep/lock/cancel. 종료와 재시작은 최소 10초 여유를 둡니다. delay(초)면 그만큼 뒤에."""
    global _sleep_timer
    _record("power", cmd) if not delay else _record("power", cmd, delay)
    if cmd == "sleep" and delay:
        import threading
        if _sleep_timer:
            _sleep_timer.cancel()
        _sleep_timer = threading.Timer(delay, power, ["sleep"])
        _sleep_timer.daemon = True
        _sleep_timer.start()
        return
    if cmd == "cancel" and _sleep_timer:
        _sleep_timer.cancel()
        _sleep_timer = None
    if not IS_WIN:
        return
    wait = str(max(10, int(delay)))
    if cmd == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", wait], creationflags=0x08000000)
    elif cmd == "restart":
        subprocess.Popen(["shutdown", "/r", "/t", wait], creationflags=0x08000000)
    elif cmd == "cancel":
        subprocess.Popen(["shutdown", "/a"], creationflags=0x08000000)
    elif cmd == "lock":
        import ctypes
        ctypes.windll.user32.LockWorkStation()
    elif cmd == "sleep":
        subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=0x08000000)


def monitor_off() -> None:
    """화면만 끔 (마우스를 움직이거나 키를 누르면 다시 켜짐)."""
    _record("monitor_off")
    if not IS_WIN:
        return
    import ctypes
    time.sleep(2.5)   # 말이 끝난 뒤에 끄도록 잠깐 기다림
    ctypes.windll.user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)


def dark_mode(on: bool) -> bool:
    """윈도우 앱·작업 표시줄 어두운 모드 켜고 끄기. 바꾸기 전 값을 돌려줌 (되돌리기용)."""
    _record("dark_mode", on)
    if not IS_WIN:
        return not on
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
        try:
            was_dark = winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            was_dark = False
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, 0 if on else 1)
    try:   # 열린 창들이 바로 바뀌도록 알림
        import ctypes
        res = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 2, 300, ctypes.byref(res))
    except Exception:  # noqa: BLE001
        pass
    return was_dark


def brightness(dir_: str = "", value: int | None = None) -> int | None:
    """모니터 밝기 (노트북·일부 모니터만). 바뀐 값, 못 바꾸면 None."""
    _record("brightness", dir_, value)
    if not IS_WIN:
        return 50 if value is None else value
    ps = ("$m=Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop|Select -First 1;"
          "$c=[int]$m.CurrentBrightness;")
    if value is not None:
        ps += f"$n={int(value)};"
    else:
        ps += "$n=$c" + ("+20" if dir_ == "up" else "-20") + ";"
    ps += ("if($n -gt 100){$n=100};if($n -lt 0){$n=0};"
           "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods|Select -First 1)|"
           "Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{Timeout=1;Brightness=[byte]$n}|Out-Null;$n")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                             timeout=6, creationflags=0x08000000)
        return int(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 and out.stdout.strip() else None
    except Exception:  # noqa: BLE001
        return None


def screenshot() -> None:
    hotkey("win", "shift", "s")
