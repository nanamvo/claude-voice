"""눈: 지금 화면에 떠 있는 글자(영상 제목·버튼 이름)를 이 PC 안에서만 읽고, 말한 것과 소리가 비슷한 걸 찾아 누름.

- 먼저 윈도우 UI 자동화(창이 스스로 알려 주는 링크·목록 이름과 위치)로 읽고,
- 그게 안 되면 그 창만 사진으로 찍어 윈도우 내장 글자 인식(OCR)으로 읽음.
- 화면 내용은 PC 밖으로 보내지 않음 (AI 에도 안 보냄).
- 말한 것과 비교는 '소리 나는 대로' (북어 나옴 = 부거 나옴)."""
from __future__ import annotations

import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass

from text_utils import similarity, sound_key

log = logging.getLogger(__name__)
IS_WIN = os.name == "nt"

# 시험에서 화면 글자 목록을 바꿔 끼울 수 있게: 함수(hwnd) -> list[Item]
_FAKE_ITEMS = None


@dataclass
class Item:
    name: str
    x: int
    y: int


UIA_PS = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$h = [IntPtr][long]$args[0]
$root = [Windows.Automation.AutomationElement]::FromHandle($h)
$A = [Windows.Automation.AutomationElement]
$T = [Windows.Automation.ControlType]
$c1 = New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty, $T::Hyperlink)
$c2 = New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty, $T::ListItem)
$c3 = New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty, $T::Button)
$cond = New-Object Windows.Automation.OrCondition($c1, $c2, $c3)
$all = $root.FindAll([Windows.Automation.TreeScope]::Descendants, $cond)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$n = 0
foreach ($e in $all) {
  $c = $e.Current
  $nm = $c.Name
  if (-not $nm -or $nm.Length -lt 3) { continue }
  if ($c.IsOffscreen) { continue }
  $r = $c.BoundingRectangle
  if ($r.Width -lt 20 -or $r.Height -lt 8) { continue }
  $nm = $nm -replace "[`t`r`n]", " "
  Write-Output ("{0}`t{1}`t{2}" -f [int]($r.X + $r.Width / 2), [int]($r.Y + $r.Height / 2), $nm)
  $n++
  if ($n -ge 400) { break }
}
"""

OCR_BOX_PS = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($args[0])) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language 'ko'))
if ($eng -eq $null) { $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if ($eng -eq $null) { exit 0 }
$res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding = [Text.Encoding]::UTF8
foreach ($l in $res.Lines) {
  $x1 = 1e9; $y1 = 1e9; $x2 = 0; $y2 = 0
  foreach ($w in $l.Words) { $b = $w.BoundingRect
    if ($b.X -lt $x1) { $x1 = $b.X }; if ($b.Y -lt $y1) { $y1 = $b.Y }
    if ($b.X + $b.Width -gt $x2) { $x2 = $b.X + $b.Width }; if ($b.Y + $b.Height -gt $y2) { $y2 = $b.Y + $b.Height } }
  Write-Output ("{0}`t{1}`t{2}" -f [int](($x1 + $x2) / 2), [int](($y1 + $y2) / 2), $l.Text)
}
$stream.Dispose()
"""


def _run_ps(script: str, arg: str, timeout: float) -> list[str]:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", script, arg], capture_output=True, timeout=timeout,
                           creationflags=0x08000000)
        return [ln for ln in r.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]
    except Exception as e:  # noqa: BLE001
        log.debug("화면 글자 읽기 실패: %s", e)
        return []


def _parse(lines: list[str], dx: int = 0, dy: int = 0) -> list[Item]:
    out = []
    for ln in lines:
        parts = ln.split("\t", 2)
        if len(parts) != 3:
            continue
        try:
            out.append(Item(parts[2].strip(), int(parts[0]) + dx, int(parts[1]) + dy))
        except ValueError:
            continue
    return [i for i in out if i.name]


def _window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    import ctypes
    from ctypes import wintypes
    r = wintypes.RECT()
    if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    if r.right - r.left < 50 or r.bottom - r.top < 50:
        return None
    return r.left, r.top, r.right, r.bottom


def _ocr_items(hwnd: int, timeout: float) -> list[Item]:
    rect = _window_rect(hwnd)
    if not rect:
        return []
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab(bbox=rect, all_screens=True)
        # 글자가 작으면 잘 못 읽어서 두 배로 키워 읽고 좌표는 다시 나눔
        img = img.resize((img.width * 2, img.height * 2))
        fd, path = tempfile.mkstemp(suffix=".png", prefix="cv-see-")
        os.close(fd)
        img.save(path)
    except Exception as e:  # noqa: BLE001
        log.debug("창 사진 실패: %s", e)
        return []
    try:
        items = _parse(_run_ps(OCR_BOX_PS, path, timeout))
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    return [Item(i.name, rect[0] + i.x // 2, rect[1] + i.y // 2) for i in items]


def items_on_screen(hwnd: int, timeout: float = 4.0) -> list[Item]:
    """창 안에 지금 보이는 글자들(이름+가운데 좌표). 이 PC 안에서만 읽음."""
    if _FAKE_ITEMS is not None:
        return list(_FAKE_ITEMS(hwnd))
    if not IS_WIN or os.environ.get("CLAUDE_VOICE_DRYRUN") == "1":
        return []
    items = _parse(_run_ps(UIA_PS, str(int(hwnd)), timeout))
    if len(items) < 3:
        items += _ocr_items(hwnd, timeout)
    return items


_JUNK = ("조회수", "views", "구독", "subscribe", "전 ", " ago", "재생목록", "playlist", "shorts")


def _core(name: str) -> str:
    """'제목 - 채널 조회수 3만회 2일 전' 같은 꼬리는 비교에 방해돼서 앞부분만 (원래 이름은 그대로 둠)."""
    low = name
    for j in ("조회수", " views", " 조회"):
        k = low.find(j)
        if k > 4:
            low = low[:k]
    return low


def score(spoken: str, name: str) -> float:
    """말한 것이 이름 안에 소리로 얼마나 들어 있나 (0~1). 말이 짧으면 이름의 같은 길이 조각과 비교."""
    q, c = sound_key(spoken), sound_key(_core(name))
    if len(q) < 2 or not c:
        return 0.0
    if q in c:
        return 1.0
    if len(c) <= len(q):
        return similarity(q, c)
    best = 0.0
    n = len(q)
    for i in range(0, len(c) - n + 1):
        s = similarity(q, c[i:i + n])
        if s > best:
            best = s
            if best >= 0.99:
                break
    return best


def best_match(spoken: str, items: list[Item], need: float = 0.72) -> Item | None:
    """말한 것과 가장 비슷한 화면 글자. 버튼 이름 같은 짧은 것보다 제목 같은 긴 것을 조금 더 믿음."""
    best, top = None, 0.0
    for it in items:
        if len(sound_key(it.name)) < 3:
            continue
        s = score(spoken, it.name)
        if s > top + 1e-9 or (abs(s - top) < 1e-9 and best and len(it.name) > len(best.name)):
            best, top = it, s
    if best and top >= need:
        log.info("화면에서 찾음 (%.2f): %s", top, best.name[:40])
        return best
    return None


def button_match(spoken: str, items: list[Item], need: float = 0.72) -> Item | None:
    """'확인 눌러'처럼 버튼·링크 이름을 부를 때: 짧은 이름도 받고, 소리가 똑같은 것 > 짧은 것 순으로 고름.
    (긴 영상 제목 속에 '다음'이 들어 있어도 '다음' 버튼을 먼저)"""
    q = sound_key(spoken)
    if len(q) < 2:
        return None
    ranked = []
    for it in items:
        k = sound_key(_core(it.name))
        if len(k) < 2:
            continue
        s = score(spoken, it.name)
        if s < need:
            continue
        exact = 1 if k == q else 0
        ranked.append((exact, s, -len(k), it))
    if not ranked:
        return None
    ranked.sort(key=lambda r: (r[0], r[1], r[2]), reverse=True)
    best = ranked[0][3]
    log.info("화면 버튼 찾음 (%.2f): %s", ranked[0][1], best.name[:40])
    return best
