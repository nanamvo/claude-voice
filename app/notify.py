"""알림 읽어 주기 (알림을 찾고 읽는 건 이 PC 안에서만, 읽기 전용. 소리로 바꾸는 건 tts.say_local 설정을 따름).

두 군데에서 새 알림을 알아냄:
1) 윈도우 알림 기록(wpndatabase.db) - 임시 폴더에 복사본을 만들어 그 복사본만 읽음.
   원본 파일은 열지도 고치지도 않음.
2) PC 카카오톡의 자체 알림 팝업 창 - 창이 뜬 것만 알아채고(창 목록·위치만 봄), 화면의 그 자리
   픽셀을 복사해서 윈도우에 들어 있는 글자 인식(OCR)으로 이 PC 안에서 읽음.

카카오톡 읽음 표시(숫자 1)를 지키는 약속:
- 카톡 창·채팅방·팝업을 절대 클릭하거나 앞으로 가져오거나 키를 보내지 않음.
  이 파일에는 클릭·키 입력·창 활성화 코드가 없음(테스트가 확인함).
- 카톡 데이터 파일도 열지 않음.

알림 내용은 메모리에만 잠깐(최근 30개) 두고, 디스크·인터넷으로 보내지 않음.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass, field

log = logging.getLogger("notify")
IS_WIN = sys.platform == "win32"
KEEP = 30
POLL_SEC = 1.5

# 앱 이름 (알림 기록의 PrimaryId 일부 -> 부르는 이름)
APP_NAMES = [
    (r"kakao", "카카오톡"),
    (r"discord", "디스코드"),
    (r"outlook|olk\.exe|microsoft\.office\.outlook", "아웃룩"),
    (r"teams", "팀즈"),
    (r"slack", "슬랙"),
    (r"telegram", "텔레그램"),
    (r"whatsapp", "왓츠앱"),
    (r"line", "라인"),
    (r"windowscommunicationsapps|mail", "메일"),
    (r"chrome", "크롬"),
    (r"msedge|edge", "엣지"),
    (r"firefox", "파이어폭스"),
    (r"naver|whale", "네이버"),
    (r"steam", "스팀"),
    (r"yourphone|phonelink|phone ?link", "휴대폰과 연결"),
    (r"calendar|outlookcalendar", "일정"),
]
# 소리 내 읽지 않을 시스템 알림
SKIP_APPS = re.compile(r"(windows\.systemtoast|securityandmaintenance|windows\.defender|explorer|"
                       r"microsoft\.windows\.shellexperiencehost|windows\.backup|autoplay|"
                       r"claudevoice|claude ?voice)", re.I)
# 미리보기가 꺼진 카톡 팝업에 나오는 말
NO_PREVIEW = re.compile(r"(새로운 메시지|새 메시지가|메시지가 도착|메시지를 보냈습니다|메시지가 왔습니다)")


def app_name(primary_id: str) -> str:
    p = (primary_id or "").lower()
    for pat, name in APP_NAMES:
        if re.search(pat, p):
            return name
    # 'Microsoft.Something_8wekyb3d8bbwe!App' -> 'Something'
    p = re.sub(r"_[a-z0-9]{13}!.*$", "", primary_id or "")
    p = p.split("!")[0].split("\\")[-1]
    p = re.sub(r"\.exe$", "", p, flags=re.I)
    return p.split(".")[-1] or "알림"


@dataclass
class Note:
    app: str
    title: str = ""
    body: str = ""
    at: float = field(default_factory=time.time)
    source: str = "toast"
    no_preview: bool = False

    def line(self) -> str:
        who = self.title.strip()
        body = self.body.strip()
        if self.no_preview or not (who or body):
            return f"{self.app} 알림이 왔어요."
        if who and body:
            return f"{self.app}, {who}: {body}"
        return f"{self.app}, {who or body}"


# ---------------------------------------------------------------- 1) 윈도우 알림 기록
def db_path() -> str:
    return os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Notifications",
                        "wpndatabase.db")


def parse_toast(payload) -> tuple[str, str]:
    """토스트 XML 에서 (제목, 내용)."""
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode("utf-8", "replace")
    try:
        root = ET.fromstring(payload)
    except ET.ParseError:
        return "", ""
    texts = [(t.text or "").strip() for t in root.iter() if t.tag.lower().endswith("text")]
    texts = [t for t in texts if t]
    if not texts:
        return "", ""
    return texts[0], " ".join(texts[1:3])


class ToastDB:
    """원본은 건드리지 않고, 바뀌었을 때만 임시 복사본을 만들어 새 줄만 읽음."""

    def __init__(self, path: str | None = None):
        self.path = path or db_path()
        self.last_order: int | None = None
        self._sig = None
        self.tmp = tempfile.mkdtemp(prefix="cv-notify-")
        self.ok = True

    def _signature(self):
        sig = []
        for suf in ("", "-wal"):
            try:
                st = os.stat(self.path + suf)
                sig.append((st.st_size, st.st_mtime_ns))
            except OSError:
                sig.append(None)
        return tuple(sig)

    def _copy(self) -> str | None:
        dst = os.path.join(self.tmp, "w.db")
        try:
            for suf in ("-wal", "-shm", ""):
                p = self.path + suf
                if os.path.exists(p):
                    shutil.copyfile(p, dst + suf)       # 읽기만 함
                elif os.path.exists(dst + suf):
                    os.remove(dst + suf)
            return dst
        except OSError as e:
            log.debug("알림 기록 복사 실패: %s", e)
            return None

    def poll(self) -> list[Note]:
        if not os.path.exists(self.path):
            self.ok = False
            return []
        sig = self._signature()
        if sig == self._sig and self.last_order is not None:
            return []
        self._sig = sig
        dst = self._copy()
        if not dst:
            return []
        out: list[Note] = []
        con = None
        try:
            con = sqlite3.connect(dst, timeout=1)
            rows = con.execute(
                'SELECT n."Order", n.Payload, h.PrimaryId FROM Notification n '
                'JOIN NotificationHandler h ON n.HandlerId = h.RecordId '
                'WHERE lower(n.Type) = "toast" ORDER BY n."Order"').fetchall()
            if self.last_order is None:          # 처음에는 이미 와 있던 건 안 읽음
                self.last_order = max((r[0] for r in rows), default=0)
                return []
            for order, payload, pid in rows:
                if order <= self.last_order:
                    continue
                self.last_order = order
                if SKIP_APPS.search(pid or ""):
                    continue
                title, body = parse_toast(payload)
                if title or body:
                    out.append(Note(app_name(pid), title, body, source="toast"))
        except sqlite3.Error as e:
            log.debug("알림 기록 읽기 실패: %s", e)
        finally:
            if con:
                con.close()
        return out

    def close(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


# ---------------------------------------------------------------- 2) 카톡 자체 팝업
OCR_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($args[0])) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$lang = New-Object Windows.Globalization.Language 'ko'
$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($eng -eq $null) { $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if ($eng -eq $null) { Write-Output '__NO_OCR__'; exit 0 }
$res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding = [Text.Encoding]::UTF8
foreach ($l in $res.Lines) { Write-Output $l.Text }
$stream.Dispose()
"""


def ocr_image(path: str, timeout: float = 8) -> list[str] | None:
    """윈도우 내장 글자 인식. 줄 목록, 못 쓰면 None."""
    if not IS_WIN:
        return None
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", OCR_PS, path], capture_output=True, timeout=timeout,
                           creationflags=0x08000000)
        out = r.stdout.decode("utf-8", "replace")
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        if "__NO_OCR__" in lines:
            log.warning("윈도우 한국어 글자 인식이 없어요")
            return None
        return lines
    except Exception as e:  # noqa: BLE001
        log.debug("글자 인식 실패: %s", e)
        return None


def _fix_ocr(s: str) -> str:
    # 윈도우 OCR 은 한글 글자 사이에 띄어쓰기를 넣을 때가 있음: '저 녁 먹 었 어' -> '저녁 먹었어'
    if re.fullmatch(r"(?:[가-힣] )+[가-힣]", s):
        return s.replace(" ", "")
    return re.sub(r"(?<=[가-힣]) (?=[가-힣](?:\s|$))", "", s)


def kakao_note(lines: list[str]) -> Note | None:
    """카톡 팝업 글자 -> Note. 첫 줄 보낸 사람, 나머지 내용."""
    lines = [_fix_ocr(ln) for ln in lines if ln and not re.fullmatch(r"[\d:\s오전후APMapm.]+", ln)]
    lines = [ln for ln in lines if ln not in ("카카오톡", "KakaoTalk", "답장", "X", "x")]
    if not lines:
        return None
    text = " ".join(lines)
    if NO_PREVIEW.search(text) and len(lines) <= 2:
        return Note("카카오톡", lines[0] if len(lines) > 1 else "", "", source="kakao", no_preview=True)
    return Note("카카오톡", lines[0], " ".join(lines[1:3]), source="kakao")


class KakaoPopups:
    """카톡 프로세스에 새로 뜬 작은 팝업 창만 알아챔. 창에는 아무 입력도 보내지 않음."""

    MAX_W, MAX_H = 520, 260

    def __init__(self):
        self.seen: dict[int, float] = {}
        self.tmp = tempfile.mkdtemp(prefix="cv-kakao-")

    def _windows(self) -> list[tuple[int, tuple[int, int, int, int]]]:
        import ctypes
        from ctypes import wintypes
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        found = []
        pids: dict[int, bool] = {}

        def is_kakao(pid: int) -> bool:
            if pid in pids:
                return pids[pid]
            ok = False
            h = k.OpenProcess(0x1000, False, pid)
            if h:
                size = wintypes.DWORD(520)
                buf = ctypes.create_unicode_buffer(520)
                if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    ok = os.path.basename(buf.value).lower() == "kakaotalk.exe"
                k.CloseHandle(h)
            pids[pid] = ok
            return ok

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _):
            if not u.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not is_kakao(pid.value):
                return True
            r = wintypes.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            w, h = r.right - r.left, r.bottom - r.top
            if 120 <= w <= self.MAX_W and 40 <= h <= self.MAX_H:
                found.append((int(hwnd), (r.left, r.top, r.right, r.bottom)))
            return True
        u.EnumWindows(cb, 0)
        return found

    def _grab(self, hwnd: int, rect) -> str | None:
        """화면에 보이는 그 자리의 픽셀만 복사함. 카톡 창에는 메시지 하나 보내지 않음
        (PrintWindow·WM_GETTEXT 같은 것도 안 씀)."""
        try:
            from PIL import ImageGrab
            img = ImageGrab.grab(bbox=rect, all_screens=True).convert("RGB")
            img = img.resize((img.width * 2, img.height * 2))   # 작은 글씨를 키워야 잘 읽힘
            path = os.path.join(self.tmp, "p.png")
            img.save(path)
            return path
        except Exception as e:  # noqa: BLE001
            log.debug("팝업 그림 받기 실패: %s", e)
            return None

    def poll(self) -> list[Note]:
        if not IS_WIN:
            return []
        now = time.time()
        out = []
        try:
            wins = self._windows()
        except Exception as e:  # noqa: BLE001
            log.debug("창 목록 실패: %s", e)
            return []
        alive = {h for h, _ in wins}
        for h in list(self.seen):
            if h not in alive:
                del self.seen[h]
        for hwnd, rect in wins:
            if hwnd in self.seen:
                continue
            self.seen[hwnd] = now
            time.sleep(0.25)                          # 팝업이 다 그려질 때까지
            path = self._grab(hwnd, rect)
            if not path:
                continue
            try:
                lines = ocr_image(path)
            finally:
                try:
                    os.remove(path)                   # 그림은 바로 지움
                except OSError:
                    pass
            if lines:
                n = kakao_note(lines)
                if n:
                    out.append(n)
        return out

    def close(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


# ---------------------------------------------------------------- 묶어서 지켜보기
def wanted(settings: dict, app: str) -> bool:
    if not settings.get("notify_enabled", True):
        return False
    apps = [a.strip() for a in str(settings.get("notify_apps", "")).split(",") if a.strip()]
    if not apps:
        return True
    return any(a in app or app in a for a in apps)


class Watcher:
    def __init__(self, settings: dict, on_note, sources=None):
        self.settings = settings
        self.on_note = on_note
        self.recent: deque[Note] = deque(maxlen=KEEP)
        self._stop = threading.Event()
        self.sources = sources if sources is not None else ([ToastDB(), KakaoPopups()] if IS_WIN else [])
        self._dedup: deque[tuple[str, str, str, float]] = deque(maxlen=20)
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread or not self.sources:
            return
        self.thread = threading.Thread(target=self._run, daemon=True, name="notify")
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        for s in self.sources:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass

    def _dup(self, n: Note) -> bool:
        # 카톡이 윈도우 알림과 자체 팝업을 둘 다 쓰면 같은 걸 두 번 읽지 않게
        key = (n.app, n.title.replace(" ", ""), n.body.replace(" ", "")[:20])
        for a, t, b, at in self._dedup:
            if (a, t, b) == key and n.at - at < 10:
                return True
        self._dedup.append((*key, n.at))
        return False

    def poll_once(self) -> list[Note]:
        got = []
        for s in self.sources:
            try:
                got.extend(s.poll())
            except Exception:  # noqa: BLE001
                log.exception("알림 확인 실패")
        out = []
        for n in got:
            if self._dup(n) or not wanted(self.settings, n.app):
                continue
            self.recent.append(n)
            out.append(n)
        return out

    def _run(self) -> None:
        while not self._stop.wait(POLL_SEC):
            if not self.settings.get("notify_enabled", True):
                continue
            for n in self.poll_once():
                try:
                    self.on_note(n)
                except Exception:  # noqa: BLE001
                    log.exception("알림 처리 실패")

    def latest(self, app: str = "", since: float = 0, limit: int = 5) -> list[Note]:
        items = [n for n in self.recent if n.at >= since and (not app or app in n.app)]
        return items[-limit:]

    def clear(self) -> None:
        self.recent.clear()
