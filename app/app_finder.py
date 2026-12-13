"""설치된 프로그램·게임을 스스로 찾기.

설정에 미리 넣어 두지 않아도 말로 켤 수 있게, 이 PC 에 깔린 것을 모아 둡니다.
- 시작 메뉴·바탕화면 바로가기
- Windows 앱 목록 (Get-StartApps: 스토어 앱, Xbox 게임 포함)
- Steam 라이브러리 (steam://rungameid/<appid>)
- Epic Games 런처

말한 이름이 영어 이름과 달라도 ("유희왕 마스터 듀얼" ↔ "Yu-Gi-Oh! Master Duel"),
받아쓰기가 조금 틀려도 ("마스터드") 맞출 수 있게
1) 한 번 맞춘 이름은 기억해 두고 (app_aliases.json)
2) 한글을 로마자로 바꿔 소리로 비교하고
3) 그래도 애매하면 연결된 AI(Gemini / Claude Pro)에게 목록 중에서 고르게 합니다.
목록은 프로그램 이름과 실행 방법뿐이고, 파일 내용은 읽지 않습니다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from config import load_json, save_json
from text_utils import levenshtein, normalize, similarity

log = logging.getLogger("app_finder")
IS_WIN = sys.platform == "win32"
INDEX_FILE = "app_index.json"
ALIAS_FILE = "app_aliases.json"
RESCAN_SEC = 30 * 60

_SKIP = re.compile(r"(uninstall|제거|readme|help|도움말|redistributable|steamworks common|proton|"
                   r"steam linux runtime|directx|vcredist|license|라이선스|release notes|website|웹 사이트)", re.I)


@dataclass
class Entry:
    name: str
    target: str
    source: str  # start / store / steam / epic / desktop

    def to_dict(self) -> dict:
        return {"name": self.name, "target": self.target, "source": self.source}


# ---------------------------------------------------------------- 모으기

def _start_dirs() -> list[tuple[Path, str]]:
    dirs = []
    for env, sub in (("ProgramData", r"Microsoft\Windows\Start Menu\Programs"),
                     ("APPDATA", r"Microsoft\Windows\Start Menu\Programs")):
        base = os.environ.get(env)
        if base:
            dirs.append((Path(base) / sub, "start"))
    home = Path.home()
    for d in (home / "Desktop", home / "OneDrive" / "Desktop", home / "OneDrive" / "바탕 화면",
              Path(os.environ.get("PUBLIC", "C:/Users/Public")) / "Desktop"):
        dirs.append((d, "desktop"))
    return [(d, s) for d, s in dirs if d.exists()]


def scan_shortcuts() -> list[Entry]:
    out = []
    for d, src in _start_dirs():
        try:
            for p in d.rglob("*"):
                if p.suffix.lower() in (".lnk", ".url", ".appref-ms") and not _SKIP.search(p.stem):
                    out.append(Entry(p.stem, str(p), src))
        except OSError:
            continue
    return out


def scan_store_apps(timeout: float = 20) -> list[Entry]:
    """Get-StartApps: 시작 메뉴에 보이는 모든 앱 (스토어·Xbox 앱 포함)."""
    if not IS_WIN:
        return []
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, timeout=timeout, creationflags=0x08000000)
        data = json.loads(r.stdout.decode("utf-8", "replace") or "[]")
    except Exception as e:  # noqa: BLE001
        log.info("앱 목록 읽기 실패: %s", e)
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for a in data:
        name, appid = (a.get("Name") or "").strip(), (a.get("AppID") or "").strip()
        if name and appid and not _SKIP.search(name):
            out.append(Entry(name, "shell:AppsFolder\\" + appid, "store"))
    return out


def steam_root() -> Path | None:
    if IS_WIN:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                p = Path(winreg.QueryValueEx(k, "SteamPath")[0])
                if p.exists():
                    return p
        except OSError:
            pass
    for p in (Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam",
              Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Steam",
              Path.home() / ".steam" / "steam", Path.home() / ".local" / "share" / "Steam"):
        if p.exists():
            return p
    return None


def steam_libraries(root: Path) -> list[Path]:
    libs = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    try:
        text = vdf.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'"path"\s+"([^"]+)"', text):
            p = Path(m.group(1).replace("\\\\", "\\"))
            if p not in libs:
                libs.append(p)
    except OSError:
        pass
    return libs


def scan_steam(root: Path | None = None) -> list[Entry]:
    root = root or steam_root()
    if not root:
        return []
    out = []
    for lib in steam_libraries(root):
        try:
            files = list((lib / "steamapps").glob("appmanifest_*.acf"))
        except OSError:
            continue
        for f in files:
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            appid = re.search(r'"appid"\s+"(\d+)"', text)
            name = re.search(r'"name"\s+"([^"]+)"', text)
            if appid and name and not _SKIP.search(name.group(1)) and appid.group(1) != "228980":
                out.append(Entry(name.group(1), f"steam://rungameid/{appid.group(1)}", "steam"))
    return out


def scan_epic() -> list[Entry]:
    base = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    out = []
    try:
        files = list(base.glob("*.item"))
    except OSError:
        return out
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            continue
        name, app = d.get("DisplayName"), d.get("AppName")
        if not name or not app or _SKIP.search(name):
            continue
        ns, item = d.get("CatalogNamespace"), d.get("CatalogItemId")
        key = f"{ns}:{item}:{app}" if ns and item else app
        out.append(Entry(name, f"com.epicgames.launcher://apps/{key}?action=launch&silent=true", "epic"))
    return out


def scan_all() -> list[Entry]:
    """중복은 게임 런처 쪽을 먼저 남김 (steam/epic > 바로가기 > 앱 목록)."""
    seen: dict[str, Entry] = {}
    for group in (scan_steam(), scan_epic(), scan_shortcuts(), scan_store_apps()):
        for e in group:
            k = key_of(e.name)
            if k and k not in seen:
                seen[k] = e
    return list(seen.values())


# ---------------------------------------------------------------- 목록 보관

_lock = threading.Lock()
_index: list[Entry] | None = None
_scanned_at = 0.0


def index(wait: bool = False) -> list[Entry]:
    """모아 둔 목록. 처음엔 저장해 둔 파일을 쓰고, 뒤에서 새로 모읍니다."""
    global _index
    with _lock:
        if _index is None:
            _index = [Entry(**d) for d in load_json(INDEX_FILE, []) if isinstance(d, dict) and d.get("name")]
    if wait and (not _index or time.time() - _scanned_at > RESCAN_SEC):
        refresh()
    return _index or []


def refresh() -> list[Entry]:
    global _index, _scanned_at
    try:
        items = scan_all()
    except Exception:  # noqa: BLE001
        log.exception("프로그램 목록 모으기 실패")
        return _index or []
    with _lock:
        _index = items
        _scanned_at = time.time()
    try:
        save_json(INDEX_FILE, [e.to_dict() for e in items])
    except OSError:
        pass
    log.info("설치된 프로그램 %d개 찾음 (스팀 %d)", len(items), sum(e.source == "steam" for e in items))
    return items


def start_background() -> None:
    """켤 때 한 번, 그 뒤 30분마다 다시 모읍니다."""
    def loop():
        while True:
            refresh()
            time.sleep(RESCAN_SEC)
    threading.Thread(target=loop, daemon=True, name="app-scan").start()


def games() -> list[Entry]:
    return [e for e in index() if e.source in ("steam", "epic")]


# ---------------------------------------------------------------- 기억한 이름

def remember(spoken: str, entry: Entry) -> None:
    k = key_of(spoken)
    if not k:
        return
    data = load_json(ALIAS_FILE, {})
    data[k] = entry.to_dict()
    save_json(ALIAS_FILE, data)


def remembered(spoken: str) -> Entry | None:
    d = load_json(ALIAS_FILE, {}).get(key_of(spoken))
    if isinstance(d, dict) and d.get("target"):
        return Entry(d.get("name", spoken), d["target"], d.get("source", "start"))
    return None


# ---------------------------------------------------------------- 소리로 비교

_CHO = ["g", "kk", "n", "d", "tt", "r", "m", "b", "pp", "s", "ss", "", "j", "jj", "ch", "k", "t", "p", "h"]
_JUNG = ["a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa", "wae", "oe", "yo", "u", "wo", "we", "wi",
         "yu", "eu", "ui", "i"]
_JONG = ["", "k", "k", "k", "n", "n", "n", "t", "l", "l", "l", "l", "l", "l", "l", "l", "m", "p", "p", "t",
         "t", "ng", "t", "t", "k", "t", "p", "t"]


def romanize(text: str) -> str:
    out = []
    for ch in text:
        c = ord(ch) - 0xAC00
        if 0 <= c < 11172:
            out.append(_CHO[c // 588] + _JUNG[(c % 588) // 28] + _JONG[c % 28])
        else:
            out.append(ch)
    return "".join(out)


def key_of(name: str) -> str:
    t = unicodedata.normalize("NFKC", name or "").lower()
    t = re.sub(r"[™®©]", "", t)
    return re.sub(r"[\W_]+", "", t)


# 영어 이름을 한글로 적을 때 바뀌는 소리를 한쪽으로 모아, 자음 뼈대만 비교
_DIGRAPH = [("ph", "p"), ("th", "s"), ("sh", "s"), ("ch", "j"), ("ck", "k"), ("ng", "n"), ("qu", "k")]
_SINGLE = str.maketrans({"f": "p", "v": "b", "c": "k", "q": "k", "x": "s", "z": "j", "l": "r",
                         "g": "k", "d": "t", "b": "p"})


def sound_key(text: str) -> str:
    t = romanize(unicodedata.normalize("NFKC", text or "").lower())
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    words = []
    for w in t.split():
        for a, b in _DIGRAPH:
            w = w.replace(a, b)
        w = w.translate(_SINGLE)
        w = re.sub(r"r(?=[^aeiouy]|$)", "", w)        # 영어의 받침 r 은 한글에서 안 들림
        w = re.sub(r"[hwy]", "", w)
        w = w[:1] + re.sub(r"[aeiou]", "", w[1:])      # 첫 소리만 모음 남김
        w = re.sub(r"(.)\1+", r"\1", w)
        if w:
            words.append(w)
    return " ".join(words)


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return 1.0 - levenshtein(a, b) / max(len(a), len(b))


def sound_score(spoken: str, name: str) -> float:
    """0~1. 한글로 말한 이름과 영어 이름의 소리가 얼마나 비슷한지."""
    a, b = sound_key(spoken), sound_key(name)
    if not a or not b:
        return 0.0
    ja, jb = a.replace(" ", ""), b.replace(" ", "")
    best = _ratio(ja, jb)
    # 긴 이름의 앞부분만 말하는 경우 ("엘든 링" ↔ "ELDEN RING NIGHTREIGN")
    if len(jb) > len(ja):
        best = max(best, 0.93 * _ratio(ja, jb[: len(ja)]))
    return best


def local_score(spoken: str, e: Entry) -> float:
    s, n = key_of(spoken), key_of(e.name)
    if not s or not n:
        return 0.0
    if s == n:
        return 1.0
    if len(s) >= 3 and (n.startswith(s) or s in n):
        return 0.92
    score = sound_score(spoken, e.name)
    if not s.isascii() and not n.isascii():
        score = max(score, similarity(s, n))
    return score


def rank(spoken: str, items: list[Entry] | None = None, top: int = 5) -> list[tuple[float, Entry]]:
    items = index() if items is None else items
    scored = sorted(((local_score(spoken, e), e) for e in items), key=lambda x: -x[0])
    return scored[:top]


# ---------------------------------------------------------------- AI 에게 고르게 하기

def ai_pick(spoken: str, items: list[Entry], settings: dict) -> tuple[Entry | None, bool]:
    """(고른 것, 확실한지). 연결된 AI 가 없거나 실패하면 (None, False)."""
    try:
        import fallback_ai as fb
    except Exception:  # noqa: BLE001
        return None, False
    if not fb.order(settings):
        return None, False
    # 소리가 가까운 것부터, 게임은 모두 넣고, 최대 250개
    ranked = sorted(items, key=lambda e: -local_score(spoken, e))
    pool = ranked[:150] + [e for e in ranked[150:] if e.source in ("steam", "epic")]
    pool = pool[:250]
    lines = "\n".join(f"{i}. {e.name}" for i, e in enumerate(pool))
    system = ("너는 윈도우 음성비서야. 사용자가 말로 켜 달라고 한 프로그램이 설치된 목록 중 어느 것인지 골라. "
              "말은 음성 받아쓰기라 틀릴 수 있어(예: '마스터드'는 '마스터 듀얼'). 한국어 발음 표기, 줄임말"
              "(롤=League of Legends, 배그=PUBG, 마크=Minecraft), 한글 이름과 영어 이름을 모두 고려해. "
              '답: {"index": 번호 또는 null, "sure": true 또는 false}. 목록에 없으면 index 는 null.')
    user = f"사용자가 켜 달라고 한 이름: {spoken}\n\n설치된 목록:\n{lines}"
    try:
        data, _by = fb.complete_json(settings, system, user, max_tokens=60)
    except Exception:  # noqa: BLE001
        log.exception("AI 로 프로그램 고르기 실패")
        return None, False
    if not data:
        return None, False
    idx = data.get("index")
    if isinstance(idx, int) and 0 <= idx < len(pool):
        return pool[idx], bool(data.get("sure"))
    return None, False


# ---------------------------------------------------------------- 한 번에

@dataclass
class Found:
    entry: Entry | None
    sure: bool          # True 면 바로 켜고, False 면 "○○ 말씀이세요?" 하고 물어봄
    how: str = ""       # remembered / local / ai / guess


def resolve(spoken: str, settings: dict | None = None, use_ai: bool = True) -> Found:
    spoken = (spoken or "").strip()
    if not spoken:
        return Found(None, False)
    e = remembered(spoken)
    if e:
        return Found(e, True, "remembered")
    items = index(wait=True)
    if not items:
        return Found(None, False)
    ranked = rank(spoken, items, top=3)
    best_score, best = ranked[0]
    second = ranked[1][0] if len(ranked) > 1 else 0.0
    if best_score >= 0.92 and best_score - second >= 0.05:
        return Found(best, True, "local")
    if use_ai and settings is not None:
        pick, sure = ai_pick(spoken, items, settings)
        if pick:
            return Found(pick, sure, "ai")
    if best_score >= 0.55:
        return Found(best, False, "guess")
    return Found(None, False)


def steam_store_url(query: str) -> str:
    from urllib.parse import quote
    return "https://store.steampowered.com/search/?term=" + quote(query)


def normalize_spoken(name: str) -> str:
    return normalize(name)
