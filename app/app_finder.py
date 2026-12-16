"""설치된 프로그램·게임을 스스로 찾기.

설정에 미리 넣어 두지 않아도 말로 켤 수 있게, 이 PC 에 깔린 것을 모아 둡니다.
- 시작 메뉴·바탕화면 바로가기
- Windows 앱 목록 (Get-StartApps: 스토어 앱, Xbox 게임 포함)
- Steam 라이브러리 (steam://rungameid/<appid>)
- Epic Games 런처
- CurseForge 마인크래프트 인스턴스 (예: "더지랜드 26.3")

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
from text_utils import levenshtein, normalize, similarity, to_jamo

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
    source: str  # start / store / steam / epic / desktop / curseforge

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


_custom_cf_dir: str | None = None


def set_curseforge_dir(path: str | None) -> None:
    global _custom_cf_dir
    _custom_cf_dir = path or None


def scan_curseforge() -> list[Entry]:
    import curseforge
    return [Entry(name, curseforge.target_for(folder), "curseforge")
            for name, folder in curseforge.scan(_custom_cf_dir)]


def scan_all() -> list[Entry]:
    """중복은 게임 런처 쪽을 먼저 남김 (steam/epic/curseforge > 바로가기 > 앱 목록)."""
    seen: dict[str, Entry] = {}
    for group in (scan_steam(), scan_epic(), scan_curseforge(), scan_shortcuts(), scan_store_apps()):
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
    return [e for e in index() if e.source in GAME_SOURCES]


GAME_SOURCES = ("steam", "epic", "curseforge")


# ---------------------------------------------------------------- 기억한 이름

def remember(spoken: str, entry: Entry) -> None:
    k = key_of(spoken)
    if not k:
        return
    data = load_json(ALIAS_FILE, {})
    data[k] = dict(entry.to_dict(), said=spoken.strip()[:30])
    save_json(ALIAS_FILE, data)


def remembered(spoken: str) -> Entry | None:
    d = load_json(ALIAS_FILE, {}).get(key_of(spoken))
    if isinstance(d, dict) and d.get("target"):
        return Entry(d.get("name", spoken), d["target"], d.get("source", "start"))
    return None



# ---------------------------------------------------------------- 한글 이름

# 영어 이름에 들어 있는 말 -> 한국에서 부르는 이름. 받아쓰기 힌트와 이름 맞추기에 같이 씁니다.
KO_NAMES: list[tuple[str, str]] = [
    ("yu-gi-oh! master duel", "유희왕 마스터 듀얼"), ("yu-gi-oh", "유희왕"),
    ("pubg", "배틀그라운드"), ("battlegrounds", "배틀그라운드"), ("league of legends", "리그 오브 레전드"),
    ("valorant", "발로란트"), ("overwatch", "오버워치"), ("maplestory", "메이플스토리"), ("lost ark", "로스트아크"),
    ("minecraft", "마인크래프트"), ("counter-strike", "카운터 스트라이크"), ("apex legends", "에이펙스 레전드"),
    ("elden ring", "엘든 링"), ("grand theft auto", "지티에이"), ("lethal company", "리썰 컴퍼니"),
    ("palworld", "팰월드"), ("stardew valley", "스타듀 밸리"), ("terraria", "테라리아"),
    ("monster hunter", "몬스터 헌터"), ("dead by daylight", "데드 바이 데이라이트"),
    ("baldur's gate", "발더스 게이트"), ("cyberpunk 2077", "사이버펑크"), ("diablo", "디아블로"),
    ("starcraft", "스타크래프트"), ("hearthstone", "하스스톤"), ("destiny 2", "데스티니 가디언즈"),
    ("dota 2", "도타"), ("rainbow six", "레인보우 식스"), ("sudden attack", "서든어택"),
    ("fc online", "피파 온라인"), ("eternal return", "이터널 리턴"), ("genshin impact", "원신"),
    ("honkai: star rail", "스타레일"), ("zenless zone zero", "젠레스 존 제로"), ("blue archive", "블루 아카이브"),
    ("fall guys", "폴 가이즈"), ("among us", "어몽어스"), ("rocket league", "로켓 리그"), ("fortnite", "포트나이트"),
    ("hollow knight", "할로우 나이트"), ("sekiro", "세키로"), ("dark souls", "다크 소울"), ("valheim", "발헤임"),
    ("rust", "러스트"), ("the finals", "더 파이널스"), ("helldivers", "헬다이버즈"), ("raft", "래프트"),
    ("discord", "디스코드"), ("steam", "스팀"), ("google chrome", "크롬"), ("kakaotalk", "카카오톡"),
    ("notepad", "메모장"), ("calculator", "계산기"), ("spotify", "스포티파이"), ("photoshop", "포토샵"),
    ("illustrator", "일러스트레이터"), ("premiere pro", "프리미어"), ("after effects", "애프터 이펙트"),
    ("figma", "피그마"), ("notion", "노션"), ("ulanzi", "울란지"), ("curseforge", "커스포지"),
    ("curseforge", "커즈포지"), ("curseforge", "컬스포지"),
    # 줄임말
    ("minecraft", "마크"), ("league of legends", "롤"), ("pubg", "배그"), ("battlegrounds", "배그"),
    ("overwatch", "옵치"), ("maplestory", "메이플"), ("lost ark", "로아"), ("discord", "디코"),
    ("kakaotalk", "카톡"), ("yu-gi-oh! master duel", "마스터 듀얼"), ("yu-gi-oh! master duel", "마듀"),
    ("netflix", "넷플릭스"), ("netflix", "넷플"), ("valorant", "발로"), ("melon", "멜론"),
    ("league of legends", "놀"),   # 받아쓰기가 '롤'을 '놀'로 자주 적음 (받아쓰기 힌트로는 보내지 않음)
    ("battle.net", "배틀넷"), ("epic games", "에픽게임즈"), ("microsoft edge", "엣지"), ("excel", "엑셀"),
    ("powerpoint", "파워포인트"), ("visual studio code", "비주얼 스튜디오 코드"), ("obs studio", "오비에스"),
]


# 잘못 받아쓴 모양이라 이름 맞추기에만 쓰고, 받아쓰기 힌트로는 보내지 않는 말
HEARD_ONLY = {"놀"}


def ko_names(name: str) -> list[str]:
    """'Yu-Gi-Oh! Master Duel' -> ['유희왕 마스터 듀얼', '유희왕']"""
    low = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", name or "").lower())  # 스팀 이름엔 빈칸이 두 번 들어간 것도 있음
    out = []
    for en, ko in KO_NAMES:
        if re.search(r"(?<![a-z])" + re.escape(en) + r"(?![a-z])", low) and ko not in out:
            out.append(ko)
    return out


def say_name(e: "Entry") -> str:
    """말로 할 때 쓸 이름 (영어 이름을 그대로 읽으면 어색하니 한글 이름이 있으면 그걸)."""
    ko = ko_names(e.name)
    return ko[0] if ko else e.name


def launch_line(e: "Entry", ok: bool = True, tail: str = "") -> str:
    """켤 때 할 말. CurseForge 인스턴스는 바로 실행하는 방법이 없어서 Play 만 눌러 달라고 함."""
    if e.target.startswith("curseforge-instance:"):
        if not ok:
            return "커스포지 프로그램을 이 컴퓨터에서 못 찾았어요."
        return f"커스포지에서 {instance_name(e)} 켤게요."
    return f"{say_name(e)} 켤게요.{(' ' + tail) if tail else ''}"


def instance_name(e: "Entry") -> str:
    """CurseForge 인스턴스의 실제 이름 (말한 이름 말고, 화면에 보이는 이름)."""
    if e.target.startswith("curseforge-instance:"):
        import curseforge
        return curseforge.read_name(Path(e.target[len("curseforge-instance:"):]))
    return e.name


def curseforge_app() -> "Entry | None":
    """CurseForge 프로그램 바로가기 (인스턴스 말고)."""
    for e in index():
        if e.source != "curseforge" and "curseforge" in e.name.lower():
            return e
    return None


def is_game_target(target: str) -> bool:
    t = (target or "").lower()
    return t.startswith(("steam://rungameid", "com.epicgames.launcher://", "curseforge-instance:"))


# 영어 글자 하나를 한글 읽는 소리로 ('유형 마스터 D' -> '유형 마스터 디')
_LETTER_KO = dict(zip("abcdefghijklmnopqrstuvwxyz",
                      ["에이", "비", "씨", "디", "이", "에프", "지", "에이치", "아이", "제이", "케이", "엘", "엠",
                       "엔", "오", "피", "큐", "알", "에스", "티", "유", "브이", "더블유", "엑스", "와이", "지"]))


def _ko_tokens(text: str) -> list[str]:
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = re.sub(r"[^0-9a-z가-힣 ]", " ", t)
    out = []
    for w in t.split():
        if len(w) == 1 and w in _LETTER_KO:
            out.append(_LETTER_KO[w])
        else:
            out.append(w)
    return out


def _tok_sim(a: str, b: str) -> float:
    if a == b:
        return 1.0
    ja, jb = to_jamo(a), to_jamo(b)
    r = _ratio(ja, jb)
    # 받아쓰기가 뒷부분을 놓친 경우 ('디' <- '듀얼', '마스터드' <- '마스터 듀얼')
    if ja and jb and ja[0] == jb[0]:
        r = max(r, 0.6 if len(ja) <= 2 else 0.0, 0.9 * _ratio(ja, jb[: len(ja)]) if len(jb) > len(ja) else 0.0)
    return r


def hangul_score(spoken: str, ko: str) -> float:
    """한글 이름끼리 낱말 단위 소리 비교. '유형 마스터 D' ~ '유희왕 마스터 듀얼'."""
    sa, sb = _ko_tokens(spoken), _ko_tokens(ko)
    if not sa or not sb:
        return 0.0
    whole = _ratio(to_jamo("".join(sa)), to_jamo("".join(sb)))
    if len(sa) == 1 and len(sb) > 1:
        # 띄어 말한 이름을 붙여서 받아쓴 경우 ('마스터드' <- '마스터 듀얼')
        for i in range(len(sb)):
            for j in range(i + 2, len(sb) + 1):
                whole = max(whole, 0.95 * _tok_sim(sa[0], "".join(sb[i:j])))
    if len(sa) == 1 or len(sb) == 1:
        return whole
    # 순서대로 짝지어 평균 (말한 낱말 수 기준, 빠진 낱말은 조금 깎음)
    n = min(len(sa), len(sb))
    pair = sum(_tok_sim(sa[i], sb[i]) for i in range(n)) / max(len(sa), len(sb))
    if len(sa) < len(sb):
        pair = max(pair, sum(_tok_sim(sa[i], sb[i]) for i in range(n)) / len(sa) * 0.9)
    return max(whole, pair)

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
        best = max(best, 0.86 * _ratio(ja, jb[: len(ja)]))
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
    if not s.isascii():
        for ko in ko_names(e.name):
            k = key_of(ko)
            if s == k:
                return 0.99
            if len(s) >= 2 and (k.startswith(s) or (len(s) >= 3 and s in k)):
                score = max(score, 0.92)
            score = max(score, hangul_score(spoken, ko))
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
    pool = ranked[:150] + [e for e in ranked[150:] if e.source in GAME_SOURCES]
    pool = pool[:250]
    lines = "\n".join(f"{i}. {e.name}" + (f" ({', '.join(ko_names(e.name))})" if ko_names(e.name) else "")
                      for i, e in enumerate(pool))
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


_LAUNCHER_WORDS = ("커스포지", "스팀", "에픽", "에픽게임즈", "배틀넷", "마크", "마인크래프트")


def strip_launcher(spoken: str) -> str:
    """'커즈포즈의 더지랜드' -> '더지랜드' (앞에 붙은 런처 이름은 빼고 찾기). 못 빼면 그대로."""
    m = re.match(r"^\s*(\S+?)(?:의|에서|에)?\s+(\S.*)$", spoken or "")
    if not m:
        return spoken
    head = m.group(1)
    for w in _LAUNCHER_WORDS:
        if head == w or (len(head) >= 3 and hangul_score(head, w) >= 0.7):
            return m.group(2).strip()
    return spoken


def resolve(spoken: str, settings: dict | None = None, use_ai: bool = True) -> Found:
    spoken = (spoken or "").strip()
    if not spoken:
        return Found(None, False)
    rest = strip_launcher(spoken)
    if rest != spoken:
        found = resolve(rest, settings, use_ai=False)
        if found.entry and found.sure:
            return found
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
    # 받아쓰기가 조금 틀렸어도 후보가 하나뿐이면 묻지 않고 켬 (손 안 대고 쓰기)
    if best_score >= 0.75 and best_score - second >= 0.3:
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


# ---------------------------------------------------------------- 받아쓰기 힌트

def vocab(limit: int = 40) -> list[str]:
    """받아쓰기(Whisper)에 미리 알려 줄 이름들: 한 번 맞춘 이름, 설치된 게임, 자주 쓰는 프로그램."""
    out: list[str] = []

    def add(w: str):
        w = (w or "").strip()
        if w and w not in out and len(w) <= 30:
            out.append(w)

    for k, d in list(load_json(ALIAS_FILE, {}).items()):
        if isinstance(d, dict):
            add(d.get("said") or ("" if k.isascii() else k))
    items = list(_index or [])
    order = ([x for x in items if x.source == "curseforge"] + [x for x in items if x.source in ("steam", "epic")]
             + [x for x in items if x.source not in GAME_SOURCES])
    for e in order:
        if e.source == "curseforge":
            add(re.sub(r"\s*[\d.]+$", "", e.name))  # '더지랜드 26.3' -> '더지랜드'
        for ko in ko_names(e.name):
            if ko not in HEARD_ONLY:
                add(ko)
        if e.source in GAME_SOURCES:
            add(re.sub(r"\s+", " ", re.sub(r"[™®©]", "", e.name)))
        if len(out) >= limit:
            break
    return out[:limit]
