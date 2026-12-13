"""카카오톡 PC 앱으로 메시지 보내기.

카카오톡에는 PC에서 쓸 수 있는 공식 보내기 기능이 없어서, 사용자 PC에 켜져 있는 카카오톡 창을
윈도우 기본 기능(창 찾기, 글자 넣기, 엔터)으로 직접 조작합니다. 인터넷으로 아무것도 보내지 않아요.

주의
- 카카오톡이 켜져 있고 로그인돼 있어야 합니다 (잠금 모드면 안 됨).
- 카카오톡 업데이트로 창 구조가 바뀌면 동작하지 않을 수 있어요. 그때는 아무것도 보내지 않고 실패만 알려요.
- 채팅방 이름이 정확히 같은 창이 열렸을 때만 보냅니다. 다른 방이 열리면 보내지 않아요.
"""
from __future__ import annotations

import os
import sys
import time

IS_WIN = sys.platform == "win32"
DRYRUN = os.environ.get("CLAUDE_VOICE_DRYRUN") == "1"

WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
VK_RETURN = 0x0D

sent_log: list[tuple[str, str]] = []  # 시험용 기록 (DRYRUN)


class KakaoError(Exception):
    """code: not_windows / not_running / no_search / room_not_found / no_input / not_sent"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


MESSAGES = {
    "not_windows": "윈도우에서만 카톡을 보낼 수 있어요.",
    "not_running": "카카오톡이 켜져 있지 않아요. 카카오톡을 켜고 로그인한 뒤 다시 말씀해 주세요.",
    "no_search": "카카오톡 검색창을 찾지 못했어요. 카카오톡이 업데이트돼서 그럴 수 있어요.",
    "room_not_found": "그 이름과 똑같은 채팅방을 찾지 못해서 보내지 않았어요.",
    "no_input": "채팅방의 입력칸을 찾지 못해서 보내지 않았어요.",
    "not_sent": "보내기가 확인되지 않았어요. 카카오톡 창을 한 번 봐 주세요.",
}


_U = None


def _u():
    """64비트 파이썬에서 창 번호·글자 주소가 잘리지 않도록 인자형을 정해 둠."""
    global _U
    if _U is None:
        import ctypes
        from ctypes import wintypes as W
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.FindWindowW.argtypes = [W.LPCWSTR, W.LPCWSTR]
        u.FindWindowW.restype = W.HWND
        u.FindWindowExW.argtypes = [W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR]
        u.FindWindowExW.restype = W.HWND
        u.SendMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        u.SendMessageW.restype = W.LPARAM
        u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        u.PostMessageW.restype = W.BOOL
        u.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
        u.GetWindowThreadProcessId.restype = W.DWORD
        _U = u
    return _U


def _find(title: str, cls: str | None = None) -> int:
    return _u().FindWindowW(cls, title) or 0


def _pid(hwnd: int) -> int:
    import ctypes
    from ctypes import wintypes as W
    pid = W.DWORD(0)
    _u().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _main() -> int:
    return _find("카카오톡", "EVA_Window_Dblclk") or _find("카카오톡")


def _kakao_room(title: str, main: int) -> int:
    """제목이 정확히 같고 카카오톡 프로그램이 띄운 창만 (같은 제목의 다른 프로그램 창은 무시)."""
    h = _find(title)
    return h if h and main and _pid(h) == _pid(main) else 0


def _child(parent: int, cls: str, after: int = 0) -> int:
    return _u().FindWindowExW(parent, after, cls, None) or 0


def _set_text(hwnd: int, text: str) -> None:
    import ctypes
    buf = ctypes.create_unicode_buffer(text)
    _u().SendMessageW(hwnd, WM_SETTEXT, 0, ctypes.addressof(buf))


def _get_text(hwnd: int) -> str:
    import ctypes
    n = _u().SendMessageW(hwnd, WM_GETTEXTLENGTH, 0, 0)
    buf = ctypes.create_unicode_buffer(n + 1)
    _u().SendMessageW(hwnd, WM_GETTEXT, n + 1, ctypes.addressof(buf))
    return buf.value


def _enter(hwnd: int) -> None:
    _u().PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0)
    time.sleep(0.02)
    _u().PostMessageW(hwnd, WM_KEYUP, VK_RETURN, 0)


def _search_edits(main: int) -> list[int]:
    """메인 창의 검색칸 후보 (친구 목록, 채팅 목록 순)."""
    out = []
    root = _child(main, "EVA_ChildWindow")
    pane = 0
    while root:
        pane = _child(root, "EVA_Window", pane)
        if not pane:
            break
        edit = _child(pane, "Edit")
        if edit:
            out.append(edit)
    return out


def _wait_window(title: str, main: int, sec: float = 1.8) -> int:
    end = time.time() + sec
    while time.time() < end:
        h = _kakao_room(title, main)
        if h:
            return h
        time.sleep(0.1)
    return 0


def open_room(room: str) -> int:
    """정확히 room 이라는 제목의 채팅 창을 찾거나 엽니다. 없으면 KakaoError."""
    main = _main()
    if not main:
        raise KakaoError("not_running")
    h = _kakao_room(room, main)
    if h:
        return h
    edits = _search_edits(main)
    if not edits:
        raise KakaoError("no_search")
    for edit in reversed(edits):  # 채팅 목록 쪽 먼저, 없으면 친구 목록
        _set_text(edit, room)
        time.sleep(0.8)  # 검색 목록이 뜰 때까지
        _enter(edit)
        h = _wait_window(room, main)
        _set_text(edit, "")
        if h:
            return h
    raise KakaoError("room_not_found")


def send(room: str, text: str) -> None:
    """확인받은 글을 정확한 채팅방에 보냅니다. 실패하면 KakaoError (아무것도 안 보냄)."""
    if DRYRUN:
        sent_log.append((room, text))
        return
    if not IS_WIN:
        raise KakaoError("not_windows")
    hwnd = open_room(room)
    edit = _child(hwnd, "RICHEDIT50W") or _child(hwnd, "RichEdit50W")
    if not edit:
        raise KakaoError("no_input")
    _set_text(edit, text)
    time.sleep(0.15)
    if _get_text(edit).replace("\r\n", "\n").strip() != text.strip():
        _set_text(edit, "")
        raise KakaoError("no_input")
    _enter(edit)
    time.sleep(0.5)
    if _get_text(edit).strip():
        raise KakaoError("not_sent")


def resolve_room(name: str, names: dict | None) -> str:
    """말로 부른 이름 → 카톡 채팅방 이름 (설정 kakao_names). 없으면 부른 이름 그대로."""
    names = names or {}
    key = name.replace(" ", "").lower()
    for k, v in names.items():
        if isinstance(v, str) and k.replace(" ", "").lower() == key:
            return v
    return name
