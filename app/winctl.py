"""창 다루기: 이름으로 창 찾기, 앞으로 가져오기, 닫기, 최소화·최대화, 바탕화면 보기.

- 닫기는 프로그램에 '닫아 달라'는 신호(WM_CLOSE)만 보냅니다. 강제로 끄지 않아서
  저장 안 한 문서가 있으면 프로그램이 스스로 물어봅니다.
- 브라우저 안의 사이트(유튜브 등)는 그 탭만 닫습니다 (Ctrl+W).
- 비서 자기 창은 건드리지 않습니다.
- 윈도우가 아니면 (시험용) 아무것도 안 하고 기록만 남깁니다.
"""
from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass

import actions

IS_WIN = sys.platform == "win32"

# 말로 부르는 이름 -> 실행 파일 이름들
APP_EXE = {
    "크롬": ["chrome.exe"], "구글 크롬": ["chrome.exe"], "chrome": ["chrome.exe"],
    "엣지": ["msedge.exe"], "웨일": ["whale.exe"], "파이어폭스": ["firefox.exe"],
    "카톡": ["kakaotalk.exe"], "카카오톡": ["kakaotalk.exe"],
    "디스코드": ["discord.exe"], "스팀": ["steam.exe", "steamwebhelper.exe"],
    "메모장": ["notepad.exe"], "계산기": ["calculatorapp.exe", "calc.exe"],
    "탐색기": ["explorer.exe"], "파일 탐색기": ["explorer.exe"], "폴더": ["explorer.exe"],
    "엑셀": ["excel.exe"], "워드": ["winword.exe"], "파워포인트": ["powerpnt.exe"], "피피티": ["powerpnt.exe"],
    "한글": ["hwp.exe"], "아웃룩": ["outlook.exe", "olk.exe"],
    "포토샵": ["photoshop.exe"], "일러스트": ["illustrator.exe"], "일러스트레이터": ["illustrator.exe"],
    "프리미어": ["adobe premiere pro.exe"], "애프터이펙트": ["afterfx.exe"], "인디자인": ["indesign.exe"],
    "피그마": ["figma.exe"], "노션": ["notion.exe"], "슬랙": ["slack.exe"], "팀즈": ["ms-teams.exe", "teams.exe"],
    "텔레그램": ["telegram.exe"], "줌": ["zoom.exe"], "스포티파이": ["spotify.exe"], "멜론": ["melon.exe"],
    "비주얼 스튜디오 코드": ["code.exe"], "브이에스코드": ["code.exe"], "vs code": ["code.exe"], "vscode": ["code.exe"],
    "작업 관리자": ["taskmgr.exe"], "그림판": ["mspaint.exe"], "설정": ["systemsettings.exe"],
    "배틀넷": ["battle.net.exe"], "에픽": ["epicgameslauncher.exe"], "롤": ["leagueclientux.exe", "league of legends.exe"],
    "리그 오브 레전드": ["leagueclientux.exe", "league of legends.exe"], "발로란트": ["valorant.exe"],
    "마스터 듀얼": ["masterduel.exe"], "유희왕": ["masterduel.exe"], "유희왕 마스터 듀얼": ["masterduel.exe"],
    "마인크래프트": ["javaw.exe", "minecraft.exe"], "obs": ["obs64.exe"], "오비에스": ["obs64.exe"],
}
# 브라우저 탭 제목에 들어가는 사이트 이름
SITE_TITLE = {
    "유튜브": "youtube", "유투브": "youtube", "넷플릭스": "netflix", "네이버": "naver", "구글": "google",
    "쿠팡": "coupang", "지메일": "gmail", "메일": "mail", "인스타": "instagram", "인스타그램": "instagram",
    "트위치": "twitch", "치지직": "chzzk", "나무위키": "나무위키", "깃허브": "github", "챗지피티": "chatgpt",
    "지피티": "chatgpt", "제미나이": "gemini", "클로드": "claude", "디즈니": "disney", "웨이브": "wavve",
    "티빙": "tving", "왓챠": "watcha", "쿠팡플레이": "coupang play", "트위터": "x", "페이스북": "facebook",
}
BROWSERS = {"chrome.exe", "msedge.exe", "whale.exe", "firefox.exe", "opera.exe", "brave.exe"}
SKIP_EXE = {"textinputhost.exe", "shellexperiencehost.exe", "searchhost.exe", "startmenuexperiencehost.exe",
            "applicationframehost.exe", "lockapp.exe"}


@dataclass
class Win:
    hwnd: int
    title: str
    exe: str      # 소문자 파일 이름


def _dry() -> bool:
    return not IS_WIN or os.environ.get("CLAUDE_VOICE_DRYRUN") == "1"


# 시험에서 창 목록을 바꿔 끼울 수 있게
FAKE_WINDOWS: list[Win] | None = None


def windows() -> list[Win]:
    """보이는 최상위 창들, 위(최근)부터."""
    if FAKE_WINDOWS is not None:
        return list(FAKE_WINDOWS)
    if _dry():
        return []
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    me = os.getpid()
    out: list[Win] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if not u.IsWindowVisible(hwnd):
            return True
        n = u.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        if u.GetWindow(hwnd, 4):  # GW_OWNER: 딸린 창(대화 상자 등)은 건너뜀
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == me:
            return True
        exe = ""
        h = k.OpenProcess(0x1000, False, pid.value)
        if h:
            size = wintypes.DWORD(520)
            pbuf = ctypes.create_unicode_buffer(520)
            if k.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(size)):
                exe = os.path.basename(pbuf.value).lower()
            k.CloseHandle(h)
        if exe in SKIP_EXE or exe in ("python.exe", "pythonw.exe") and "클로드" in buf.value:
            return True
        if buf.value in ("Program Manager",):
            return True
        out.append(Win(int(hwnd), buf.value, exe))
        return True

    u.EnumWindows(cb, 0)
    return out


def _norm(s: str) -> str:
    return re.sub(r"[\s_\-.]+", "", s.lower())


def find(name: str, apps: list[dict] | None = None) -> tuple[list[Win], bool]:
    """이름에 맞는 창들과, 그게 브라우저 안의 사이트인지 여부."""
    name = name.strip()
    key = _norm(name)
    wins = windows()
    exes: set[str] = set()
    for k, v in APP_EXE.items():
        if _norm(k) == key:
            exes.update(v)
    for a in apps or []:
        if _norm(a.get("name", "")) == key and a.get("target"):
            t = os.path.basename(str(a["target"]).strip('"')).lower()
            if t.endswith(".exe"):
                exes.add(t)
    if exes:
        hit = [w for w in wins if w.exe in exes]
        if hit:
            return hit, False
    site = None
    for k, v in SITE_TITLE.items():
        if _norm(k) == key:
            site = v
    if site:
        hit = [w for w in wins if w.exe in BROWSERS and site in w.title.lower()]
        if hit:
            return hit, True
    # 창 제목에 그 이름이 들어 있으면
    if len(key) >= 2:
        hit = [w for w in wins if key in _norm(w.title)]
        if hit:
            in_browser = all(w.exe in BROWSERS for w in hit) and not exes
            return hit, in_browser
        hit = [w for w in wins if key in _norm(w.exe.removesuffix(".exe"))]
        if hit:
            return hit, False
    return [], False


def focus(w: Win) -> bool:
    actions._record("win_focus", w.title)
    if _dry():
        return True
    import ctypes
    u = ctypes.windll.user32
    if u.IsIconic(w.hwnd):
        u.ShowWindow(w.hwnd, 9)
    # 다른 프로그램이 앞에 있을 때 SetForegroundWindow 가 막히는 걸 Alt 한 번으로 풀어 줌
    u.keybd_event(0x12, 0, 0, 0)
    u.keybd_event(0x12, 0, 2, 0)
    ok = bool(u.SetForegroundWindow(w.hwnd))
    u.BringWindowToTop(w.hwnd)
    return ok


def close(w: Win) -> None:
    actions._record("win_close", w.title)
    if _dry():
        return
    import ctypes
    ctypes.windll.user32.PostMessageW(w.hwnd, 0x0010, 0, 0)  # WM_CLOSE


STILL_OPEN: set[int] = set()   # 시험용: 닫히지 않은 척할 창


def still_open(wins: list, wait: float = 0.8) -> list:
    """닫으라고 한 창 중 아직 남아 있는 것 (저장할지 묻는 창이 뜬 경우 등)."""
    if FAKE_WINDOWS is not None or _dry():
        return [w for w in wins if w.hwnd in STILL_OPEN]
    import ctypes
    u = ctypes.windll.user32
    end = time.time() + wait
    left = list(wins)
    while left and time.time() < end:
        time.sleep(0.15)
        left = [w for w in left if u.IsWindow(w.hwnd) and u.IsWindowVisible(w.hwnd)]
    return left


def close_tab(w: Win) -> None:
    """브라우저 안의 그 탭만 닫기 (앞으로 가져와서 Ctrl+W)."""
    actions._record("win_close_tab", w.title)
    if _dry():
        return
    focus(w)
    time.sleep(0.15)
    actions.hotkey("ctrl", "w")


def foreground() -> Win | None:
    if FAKE_WINDOWS is not None:
        return FAKE_WINDOWS[0] if FAKE_WINDOWS else None
    if _dry():
        return None
    import ctypes
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    wins = windows()
    for w in wins:
        if w.hwnd == hwnd:
            return w
    # 비서 자신(노치)이 앞에 있으면 그 바로 뒤 창을 '지금 보는 창'으로 봄
    pid = ctypes.c_ulong()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == os.getpid() and wins:
        return wins[0]
    return None


def show(w: Win, how: str) -> None:
    """how: min / max / restore"""
    actions._record("win_show", how, w.title)
    if _dry():
        return
    import ctypes
    ctypes.windll.user32.ShowWindow(w.hwnd, {"min": 6, "max": 3, "restore": 9}[how])


def show_desktop() -> None:
    actions.hotkey("win", "d")


def minimize_all() -> None:
    actions.hotkey("win", "m")


# ---------------------------------------------------------------- 윈도우 설정 화면
SETTINGS_PAGES = {
    "블루투스": "ms-settings:bluetooth", "와이파이": "ms-settings:network-wifi", "wifi": "ms-settings:network-wifi",
    "와이 파이": "ms-settings:network-wifi", "인터넷": "ms-settings:network-status", "네트워크": "ms-settings:network-status",
    "디스플레이": "ms-settings:display", "화면": "ms-settings:display", "해상도": "ms-settings:display",
    "밝기": "ms-settings:display", "모니터": "ms-settings:display",
    "소리": "ms-settings:sound", "사운드": "ms-settings:sound", "스피커": "ms-settings:sound", "마이크": "ms-settings:sound",
    "배터리": "ms-settings:batterysaver", "전원": "ms-settings:powersleep",
    "업데이트": "ms-settings:windowsupdate", "윈도우 업데이트": "ms-settings:windowsupdate",
    "알림": "ms-settings:notifications", "방해 금지": "ms-settings:notifications",
    "앱": "ms-settings:appsfeatures", "프로그램": "ms-settings:appsfeatures", "시작 프로그램": "ms-settings:startupapps",
    "마우스": "ms-settings:mousetouchpad", "키보드": "ms-settings:typing", "언어": "ms-settings:regionlanguage",
    "프린터": "ms-settings:printers", "배경": "ms-settings:personalization-background",
    "배경화면": "ms-settings:personalization-background", "바탕화면": "ms-settings:personalization-background",
    "테마": "ms-settings:themes", "다크 모드": "ms-settings:colors", "색": "ms-settings:colors",
    "저장 공간": "ms-settings:storagesense", "저장소": "ms-settings:storagesense",
    "개인정보": "ms-settings:privacy", "게임 모드": "ms-settings:gaming-gamemode", "날짜": "ms-settings:dateandtime",
    "시간": "ms-settings:dateandtime", "계정": "ms-settings:yourinfo", "야간 모드": "ms-settings:nightlight",
}


def settings_page(word: str) -> str | None:
    w = word.strip().lower()
    if w in SETTINGS_PAGES:
        return SETTINGS_PAGES[w]
    w2 = _norm(w)
    for k, v in SETTINGS_PAGES.items():
        if _norm(k) == w2:
            return v
    return None


def open_settings(uri: str) -> None:
    actions.open_url(uri)


# ---------------------------------------------------------------- 클립보드, 휴지통
def clipboard_text() -> str:
    actions._record("clipboard_read")
    if _dry():
        return os.environ.get("CLAUDE_VOICE_FAKE_CLIP", "")
    import subprocess
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                           capture_output=True, timeout=4, creationflags=0x08000000)
        return r.stdout.decode("utf-8", "ignore").strip() or r.stdout.decode("cp949", "ignore").strip()
    except Exception:  # noqa: BLE001
        return ""


def empty_recycle_bin() -> bool:
    actions._record("empty_recycle_bin")
    if _dry():
        return True
    import ctypes
    # SHERB_NOCONFIRMATION|NOPROGRESSUI|NOSOUND (비서가 먼저 말로 확인받음)
    return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4) in (0, -2147418113)


# ---------------------------------------------------------------- 폴더
FOLDERS = {"다운로드": "Downloads", "다운": "Downloads", "문서": "Documents", "내 문서": "Documents",
           "사진": "Pictures", "그림": "Pictures", "동영상": "Videos", "비디오": "Videos", "음악": "Music",
           "바탕화면": "Desktop", "바탕 화면": "Desktop"}


def folder_path(name: str):
    from pathlib import Path
    sub = FOLDERS.get(name.strip())
    if not sub:
        return None
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    p = home / sub
    if not p.exists() and sub == "Desktop":
        od = home / "OneDrive" / "Desktop"
        if od.exists():
            return od
    if not p.exists():
        od = home / "OneDrive" / sub
        if od.exists():
            return od
    return p


def newest_download():
    """다운로드 폴더에서 제일 최근 파일 (받는 중인 파일은 뺌)."""
    p = folder_path("다운로드")
    if not p or not p.exists():
        return None
    files = [f for f in p.iterdir() if f.is_file() and not f.name.endswith((".crdownload", ".part", ".tmp"))
             and not f.name.startswith("~$")]
    if not files:
        return None
    return max(files, key=lambda f: f.stat().st_mtime)


# ---------------------------------------------------------------- 내 PC 파일 찾기 (이름으로, 사용자 폴더 안에서만)
FILE_KINDS = {
    "엑셀": (".xlsx", ".xls", ".xlsm", ".csv"), "한글": (".hwp", ".hwpx"), "워드": (".docx", ".doc"),
    "피디에프": (".pdf",), "pdf": (".pdf",), "피피티": (".pptx", ".ppt"), "파워포인트": (".pptx", ".ppt"),
    "ppt": (".pptx", ".ppt"), "사진": (".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif"),
    "이미지": (".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif"), "영상": (".mp4", ".mov", ".mkv", ".avi"),
    "동영상": (".mp4", ".mov", ".mkv", ".avi"), "음악": (".mp3", ".flac", ".m4a", ".wav"),
    "압축": (".zip", ".7z", ".rar"), "텍스트": (".txt", ".md"), "메모": (".txt", ".md"),
}
RUN_EXTS = (".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".scr", ".com", ".lnk", ".jar", ".reg")
_SKIP_DIRS = {"appdata", "node_modules", ".git", "$recycle.bin", "windows", "program files", "program files (x86)",
              "__pycache__", ".venv", "venv", "site-packages"}
FILE_ROOTS = None   # 시험용: [Path, ...]


def _file_roots():
    from pathlib import Path
    if FILE_ROOTS is not None:
        return list(FILE_ROOTS)
    roots = []
    for n in ("바탕화면", "문서", "다운로드", "사진", "동영상", "음악"):
        p = folder_path(n)
        if p and p.exists() and p not in roots:
            roots.append(p)
    od = Path(os.environ.get("USERPROFILE") or Path.home()) / "OneDrive"
    if od.exists() and od not in roots:
        roots.append(od)
    return roots


def find_files(words: list[str], exts: tuple = (), since: float = 0.0, budget: float = 1.5, limit: int = 5):
    """이름에 words 가 다 들어간 파일을 최근 것부터. 사용자 폴더만, 깊이 5, budget 초 안에서."""
    words = [w.lower().replace(" ", "") for w in words if w.strip()]
    deadline = time.time() + budget
    hits = []
    seen = 0

    def walk(d, depth):
        nonlocal seen
        if depth > 5 or time.time() > deadline:
            return
        try:
            it = list(os.scandir(d))
        except OSError:
            return
        for e in it:
            seen += 1
            if time.time() > deadline or seen > 60000:
                return
            name = e.name
            if name.startswith((".", "~$")):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if name.lower() not in _SKIP_DIRS:
                        walk(e.path, depth + 1)
                    continue
                low = name.lower().replace(" ", "")
                if exts and not low.endswith(exts):
                    continue
                if words and not all(w in low for w in words):
                    continue
                mt = e.stat().st_mtime
                if mt < since:
                    continue
                hits.append((mt, e.path))
            except OSError:
                continue

    for r in _file_roots():
        walk(str(r), 0)
    hits.sort(reverse=True)
    from pathlib import Path
    out, dup = [], set()
    for _, p in hits:
        if p not in dup:
            dup.add(p)
            out.append(Path(p))
    return out[:limit]


def reveal(path) -> None:
    """탐색기에서 그 파일을 골라 보여 줌 (실행하지 않음)."""
    actions._record("reveal", str(path))
    if _dry():
        return
    import subprocess
    subprocess.Popen(["explorer", "/select,", str(path)])


_PLAYER_TAILS = re.compile(r"\s*[-–|]\s*(YouTube|YouTube Music|Spotify.*|멜론|Melon|지니|Genie|벅스|FLO|플로|Chrome|Microsoft​? Edge|Whale|Firefox).*$", re.I)


def now_playing() -> str:
    """유튜브·스포티파이·멜론 같은 창 제목에서 지금 나오는 것 이름을 꺼냄."""
    for w in windows():
        low = w.title.lower()
        if any(k in low for k in ("youtube", "spotify", "melon", "멜론", "genie", "지니", "bugs", "벅스", "flo")) \
                or w.exe.lower() in ("spotify.exe", "melon.exe", "genie.exe", "bugs.exe", "flo.exe"):
            name = _PLAYER_TAILS.sub("", w.title).strip()
            name = re.sub(r"^\(\d+\)\s*", "", name)      # '(3) 제목 - YouTube' 알림 숫자
            if name and name.lower() not in ("youtube", "spotify", "spotify free", "spotify premium", "멜론"):
                return name[:80]
    return ""


def own_focus() -> bool:
    """지금 키보드 입력이 비서 자신(노치·설정 창)에 가 있는지."""
    if FAKE_WINDOWS is not None or _dry():
        return False
    import ctypes
    u = ctypes.windll.user32
    pid = ctypes.c_ulong()
    u.GetWindowThreadProcessId(u.GetForegroundWindow(), ctypes.byref(pid))
    return pid.value == os.getpid()


VIDEO_TITLES = ("youtube", "유튜브")


def video_window() -> Win | None:
    """키를 보낼 영상 창: 맨 앞이 유튜브면 그 창, 아니면 열린 유튜브 창 중 맨 위."""
    front = foreground()
    if front and front.exe in BROWSERS and any(v in front.title.lower() for v in VIDEO_TITLES):
        return front
    for w in windows():
        if w.exe in BROWSERS and any(v in w.title.lower() for v in VIDEO_TITLES):
            return w
    return None


_BROWSER_TAIL = re.compile(r"[-–]\s*(Google Chrome|Chrome|Microsoft\u200b?\s*Edge|Whale|Mozilla Firefox|Firefox|Opera|Brave)\s*$", re.I)


def youtube_window() -> Win | None:
    """떠 있는 유튜브 창. 크롬으로 설치한 유튜브 앱 창(제목 끝에 'Chrome'이 없음)을 일반 탭보다 먼저."""
    hits = [w for w in windows()
            if w.exe in BROWSERS and any(v in w.title.lower() for v in VIDEO_TITLES)
            and "youtube music" not in w.title.lower()]
    if not hits:
        return None
    apps = [w for w in hits if not _BROWSER_TAIL.search(w.title)]
    return (apps or hits)[0]


def describe(w: Win | None) -> str:
    """AI 에 알려 줄 '지금 보는 창'. 창 제목(메일 제목 같은 개인 내용)은 보내지 않고 프로그램·사이트 이름만."""
    if not w:
        return ""
    title = w.title.lower()
    site = ""
    for k, v in SITE_TITLE.items():
        if (re.search(r"(^|[^a-z0-9])" + re.escape(v) + r"([^a-z0-9]|$)", title) if len(v) <= 2 else v in title):
            site = k
            break
    name = w.exe.removesuffix(".exe")
    if w.exe in BROWSERS and not _BROWSER_TAIL.search(w.title):
        name += " 웹앱 창" if site else ""
    return f"{site} ({name})" if site else name


def describe_all(limit: int = 15) -> list[str]:
    """AI 에 알려 줄 '지금 열려 있는 창들' (맨 위부터). 창 제목 대신 프로그램·사이트 이름만."""
    out: list[str] = []
    try:
        wins = windows()
    except Exception:  # noqa: BLE001
        return out
    for w in wins:
        d = describe(w)
        if d and d not in out:
            out.append(d)
        if len(out) >= limit:
            break
    return out
