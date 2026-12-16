"""화면 위 노치 / 팝업 창.

그림은 render.py 가 Pillow 로 그리고, 윈도우에서는 '레이어드 창'(UpdateLayeredWindow)으로
한 장 그대로 올려서 가장자리가 부드럽고 그림자도 진짜 투명하게 보입니다.
이 방식이 안 되는 컴퓨터면 자동으로 예전 방식(검은 바탕 + 둥근 잘라내기)으로 바뀝니다.

- 부르면 화면 맨 위 가운데에 작은 노치가 내려오고, 대답할 때만 아래로 펼쳐집니다.
- 노치를 마우스로 끌어 내리면 팝업 창으로 떨어지고, 맨 위로 다시 올리거나 두 번 누르면 노치로 돌아갑니다.
- 눌러도 지금 쓰던 창의 포커스를 빼앗지 않고, 작업 표시줄에도 안 나옵니다.
- 오른쪽 클릭: 설정 열기
"""
from __future__ import annotations

import queue
import sys
import time
import tkinter as tk

import render as R

IS_WIN = sys.platform == "win32"


def _ease(cur: float, target: float, k: float = 0.3) -> float:
    d = target - cur
    return target if abs(d) < 0.5 else cur + d * k


# ---------------------------------------------------------------- 윈도우 레이어드 창
class _Layered:
    """Tk 창 한 개를 '그림 한 장으로 보이는 창'으로 바꿈 (윈도우 전용)."""

    def __init__(self, hwnd: int):
        import ctypes
        from ctypes import wintypes as W
        self.c, self.W = ctypes, W
        self.u, self.g = ctypes.windll.user32, ctypes.windll.gdi32
        self.hwnd = hwnd

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                        ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                        ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                        ("biClrImportant", W.DWORD)]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                        ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

        self.BIH, self.BLEND = BITMAPINFOHEADER, BLENDFUNCTION
        vp = ctypes.c_void_p
        self.u.GetDC.argtypes = [vp]; self.u.GetDC.restype = vp
        self.u.ReleaseDC.argtypes = [vp, vp]
        self.g.CreateCompatibleDC.argtypes = [vp]; self.g.CreateCompatibleDC.restype = vp
        self.g.CreateDIBSection.argtypes = [vp, vp, W.UINT, ctypes.POINTER(vp), vp, W.DWORD]
        self.g.CreateDIBSection.restype = vp
        self.g.SelectObject.argtypes = [vp, vp]; self.g.SelectObject.restype = vp
        self.g.DeleteObject.argtypes = [vp]; self.g.DeleteDC.argtypes = [vp]
        self.u.UpdateLayeredWindow.argtypes = [vp, vp, ctypes.POINTER(W.POINT), ctypes.POINTER(W.SIZE), vp,
                                               ctypes.POINTER(W.POINT), W.DWORD, vp, W.DWORD]
        self.u.UpdateLayeredWindow.restype = W.BOOL
        self.u.GetWindowLongW.argtypes = [vp, ctypes.c_int]; self.u.GetWindowLongW.restype = W.LONG
        self.u.SetWindowLongW.argtypes = [vp, ctypes.c_int, W.LONG]
        GWL_EXSTYLE, WS_EX_LAYERED = -20, 0x00080000
        st = self.u.GetWindowLongW(hwnd, GWL_EXSTYLE)
        self.u.SetWindowLongW(hwnd, GWL_EXSTYLE, st | WS_EX_LAYERED)

    def push(self, img, x: int, y: int) -> bool:
        import numpy as np
        c, W = self.c, self.W
        w, h = img.size
        arr = np.asarray(img, dtype=np.uint16)
        a = arr[:, :, 3:4]
        out = np.empty((h, w, 4), dtype=np.uint8)
        out[:, :, 0:3] = ((arr[:, :, 2::-1] * a + 127) // 255).astype(np.uint8)  # 미리 곱한 알파, BGR 순서
        out[:, :, 3] = a[:, :, 0]
        data = out.tobytes()
        screen = self.u.GetDC(None)
        mem = self.g.CreateCompatibleDC(screen)
        bih = self.BIH(c.sizeof(self.BIH), w, -h, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
        bits = c.c_void_p()
        bmp = self.g.CreateDIBSection(mem, c.byref(bih), 0, c.byref(bits), None, 0)
        ok = False
        if bmp and bits:
            c.memmove(bits, data, len(data))
            old = self.g.SelectObject(mem, bmp)
            blend = self.BLEND(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
            ok = bool(self.u.UpdateLayeredWindow(self.hwnd, screen, c.byref(W.POINT(x, y)), c.byref(W.SIZE(w, h)),
                                                 mem, c.byref(W.POINT(0, 0)), 0, c.byref(blend), 2))  # ULW_ALPHA
            self.g.SelectObject(mem, old)
            self.g.DeleteObject(bmp)
        self.g.DeleteDC(mem)
        self.u.ReleaseDC(None, screen)
        return ok


class Overlay:
    NOTCH_W, NOTCH_H = R.NOTCH_W, R.NOTCH_H
    POP_W, POP_H = R.POP_W, R.POP_H
    FPS_ACTIVE, FPS_CALM = 33, 66   # ms: 움직일 땐 30fps, 가만히 있으면 15fps

    def __init__(self, root: tk.Tk, settings: dict, on_settings=None, save_settings=None):
        self.root = root
        self.settings = settings
        self.on_settings = on_settings
        self.save_settings = save_settings
        self.on_tap = None   # 말하는 중·생각 중·듣는 중에 노치를 한 번 누르면 바로 모두 멈춤
        self._q: queue.Queue = queue.Queue()
        self.state = "hidden"
        self.user_text = ""
        self.reply = ""
        self.level = 0.0
        self._lvl = 0.0
        self.mode = "notch"
        self.history: list[tuple[str, str]] = []
        self.w, self.h = float(R.NOTCH_W) * 0.6, 0.0
        self.x, self.y = 0, 0
        self._drag = None
        self._t0 = time.time()
        self._text_t = 0.0
        self._last_body = ""
        self._shown = False
        self._layer: _Layered | None = None
        self._photo = None
        self._region_key = None
        self._peek = None
        self.scale = self._dpi_scale()
        self._born = None  # 노치가 나타난 때 (빛 구슬이 처음에 살짝 커졌다 자리 잡게)
        self._orb = None   # 지금 구슬 색 (상태가 바뀌면 0.2초쯤에 걸쳐 섞여 넘어감)

        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg="#000000")
        self.canvas = tk.Canvas(self.win, bg="#000000", highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self._img_id = self.canvas.create_image(0, 0, anchor="nw")
        for wdg in (self.canvas, self.win):
            wdg.bind("<ButtonPress-1>", self._press)
            wdg.bind("<B1-Motion>", self._motion)
            wdg.bind("<ButtonRelease-1>", self._release)
            wdg.bind("<Double-Button-1>", self._double)
            wdg.bind("<Button-3>", lambda e: self.on_settings and self.on_settings())
        self.win.update_idletasks()
        self._no_activate()
        if IS_WIN and settings.get("overlay_smooth", True):
            try:
                self._layer = _Layered(self._hwnd())
            except Exception:
                self._layer = None
        if settings.get("overlay_mode") == "popup":
            self.mode = "popup"
            self._show_popup_idle()
        self.root.after(self.FPS_CALM, self._tick)

    # ------------------------------------------------------------ 바깥(다른 스레드)에서 부르는 것
    def show(self, state: str, user_text: str = "", reply: str = "") -> None:
        self._q.put(("show", state, user_text, reply))

    def hide(self) -> None:
        self._q.put(("hide",))

    def show_images(self, images: list, caption: str = "", seconds: float = 15) -> None:
        self._q.put(("images", images, caption, seconds))

    def close_images(self) -> None:
        self._q.put(("images_close",))

    def images_showing(self) -> bool:
        """사진 창이 지금 떠 있는지 ('창 닫아'가 사진인지 앞 창인지 가르는 데 씀)."""
        peek = getattr(self, "_peek", None)
        return bool(peek is not None and peek.visible)

    def set_mode(self, mode: str) -> None:
        """말로 바꾸기: 'popup' 이면 팝업으로 떼고, 'notch' 면 노치로 붙임."""
        self._q.put(("mode", mode))

    def set_level(self, level: float) -> None:
        self.level = level

    # ------------------------------------------------------------ 윈도우 설정
    def _dpi_scale(self) -> float:
        if not IS_WIN:
            return 1.0
        try:
            import ctypes
            dpi = ctypes.windll.user32.GetDpiForSystem()
            return max(1.0, min(3.0, dpi / 96.0))
        except Exception:
            return 1.0

    def _hwnd(self):
        import ctypes
        hwnd = ctypes.windll.user32.GetParent(self.win.winfo_id())
        return hwnd or int(self.win.winfo_id())

    def _no_activate(self) -> None:
        if not IS_WIN:
            return
        import ctypes
        GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW = -20, 0x08000000, 0x00000080
        hwnd = self._hwnd()
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)

    def _set_region(self, w: int, h: int, notch: bool) -> None:
        """예전 방식일 때만: 검은 사각형을 둥글게 잘라 냄."""
        key = (w, h, notch)
        if key == self._region_key or not IS_WIN:
            return
        self._region_key = key
        import ctypes
        r = int(18 * self.scale)
        top = -r if notch else 0
        rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, top, w + 1, h + 1, r * 2, r * 2)
        if not ctypes.windll.user32.SetWindowRgn(self._hwnd(), rgn, True):
            ctypes.windll.gdi32.DeleteObject(rgn)

    def _peek_top(self) -> int:
        """사진 카드는 노치 바로 아래 (팝업 모드면 화면 위쪽 고정)."""
        from image_peek import peek_top
        h = self.h if self.mode == "notch" and self.state not in ("hidden",) else 0.0
        return peek_top(h, self.scale)

    def _screen_top_center(self) -> int:
        return self.root.winfo_screenwidth() // 2

    # ------------------------------------------------------------ 큐 처리
    def _drain(self) -> None:
        while True:
            try:
                msg = self._q.get_nowait()
            except queue.Empty:
                return
            if msg[0] == "show":
                _, state, user_text, reply = msg
                if state == "listening" and self.state in ("hidden", "hiding", "idle"):
                    self.user_text, self.reply = "", ""
                if user_text and user_text != self.user_text:
                    self.user_text, self.reply = user_text, ""
                if reply:
                    self.reply = reply
                self.state = state
            elif msg[0] == "mode":
                if msg[1] == "popup" and self.mode != "popup":
                    self.mode = "popup"
                    self._region_key = None
                    self._show_popup_idle()
                    self._save_mode("popup")
                elif msg[1] == "notch" and self.mode != "notch":
                    self._dock()
            elif msg[0] == "images":
                try:
                    if self._peek is None:
                        from image_peek import Peek
                        self._peek = Peek(self.root)
                    self._peek.show(msg[1], msg[2], self.scale, self._peek_top(), msg[3])
                except Exception:  # noqa: BLE001
                    import logging
                    logging.getLogger("overlay").exception("사진 띄우기 실패")
            elif msg[0] == "images_close":
                if self._peek is not None:
                    self._peek.close()
            elif msg[0] == "hide":
                if self.user_text or self.reply:
                    if not self.history or self.history[-1] != (self.user_text, self.reply):
                        self.history.append((self.user_text, self.reply))
                        self.history = self.history[-8:]
                self.state = "idle" if self.mode == "popup" else "hiding"
                if self.mode == "notch":
                    self.user_text, self.reply = "", ""

    # ------------------------------------------------------------ 한 프레임
    def _view(self) -> R.View:
        body = self.reply or self.user_text
        if body != self._last_body:
            self._last_body = body
            self._text_t = time.time()
        fade = min(1.0, (time.time() - self._text_t) / 0.18)
        hist = list(self.history)
        style = str(self.settings.get("notch_style", "calm"))
        look = str(self.settings.get("notch_look", "strands"))
        st = self.state if self.state not in ("hidden", "hiding") else "idle"
        import notch_fx
        if look in notch_fx.FX_LOOKS:
            hi, deep = notch_fx.colors(st)
            target = tuple(hi) + tuple(deep)   # 밝은 색 + 깊은 색을 같이 섞어 넘어감
        else:
            target = tuple(R.orb_color(style, st)[:3])
        if self._orb is None or len(self._orb) != len(target):
            self._orb = tuple(float(c) for c in target)
        else:
            self._orb = tuple(_ease(c, float(tc), 0.22) for c, tc in zip(self._orb, target))
        if self.state in ("hidden", "hiding"):
            self._born = None
        elif self._born is None:
            self._born = time.time()
        born = time.time() - self._born if self._born else 9.0
        t = time.time() - self._t0
        if self._calm():
            born = 9.0                      # 나타날 때 커졌다 자리 잡는 움직임 없음
            t = t * 0.3                     # 선 물결은 아주 느리게
        return R.View(style=style, orb=self._orb, mode=self.mode, state=self.state, w=self.w, h=self.h, user_text=self.user_text,
                      reply=self.reply, level=self._lvl * (0.4 if self._calm() else 1.0), t=t, text_alpha=fade,
                      history=hist, scale=self.scale, look=look, born=born, size=self._notch_size())

    def _calm(self) -> bool:
        """윈도우에서 애니메이션을 껐거나 설정에서 '움직임 줄이기'를 켰을 때."""
        try:
            import motion
            return motion.reduced(self.settings)
        except Exception:  # noqa: BLE001
            return False

    def _notch_size(self) -> float:
        try:
            k = float(self.settings.get("notch_size", R.SIZE_DEFAULT))
        except (TypeError, ValueError):
            k = 1.0
        return max(R.SIZE_MIN, min(R.SIZE_MAX, k))

    def _tick(self) -> None:
        delay = self.FPS_CALM
        try:
            self._drain()
            # 빨리 오르고 천천히 내려감 (말소리 막대처럼 튀어 보이게)
            if self.level > self._lvl:
                self._lvl = self._lvl * 0.25 + self.level * 0.75
            else:
                self._lvl = self._lvl * 0.82 + self.level * 0.18
            if self.mode == "notch":
                v = self._view()
                tw, th = R.notch_target(v)
                moving = abs(tw - self.w) > 0.5 or abs(th - self.h) > 0.5
                k = 1.0 if self._calm() else 0.3          # 움직임 줄이기: 크기는 바로 바뀜
                self.w, self.h = _ease(self.w, tw, k), _ease(self.h, th, k)
                if self.state == "hiding" and self.h < 1.5:
                    self.state = "hidden"
                    self._hide_win()
                elif self.state != "hidden":
                    v.w, v.h = self.w, self.h
                    img = R.render_notch(v)
                    x = self._screen_top_center() - img.width // 2
                    self._present(img, x, 0, notch=True)
                    delay = self.FPS_CALM if self._calm() else self.FPS_ACTIVE
                if self._peek is not None and self._peek.visible:
                    self._peek.move(self._peek_top())   # 노치가 커지고 작아지는 대로 바로 아래 붙어 따라감
                if moving:
                    delay = 16
            else:
                v = self._view()
                img = R.render_popup(v)
                pad = int(R.SHADOW * self.scale)
                self._present(img, self.x - pad, self.y - pad, notch=False)
                delay = self.FPS_ACTIVE if self.state not in ("idle", "hidden", "hiding") or self._drag else 200
        except tk.TclError:
            return
        except Exception:
            import logging
            logging.getLogger("overlay").exception("그리기 오류")
        self.root.after(delay, self._tick)

    def _present(self, img, x: int, y: int, notch: bool) -> None:
        w, h = img.size
        if not self._shown:
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self._shown = True
        if self._layer is not None:
            # Tk 쪽 크기도 맞춰야 마우스 입력이 그 범위에서 들어옴
            geo = f"{w}x{h}+{x}+{y}"
            if self.win.geometry() != geo:
                self.win.geometry(geo)
            if self._layer.push(img, x, y):
                return
            self._layer = None  # 실패하면 예전 방식으로
            self._region_key = None
        from PIL import Image, ImageTk
        bg = Image.new("RGBA", img.size, (0, 0, 0, 255))
        if not notch:  # 그림자 여백은 잘라내고 카드만
            pad = int(R.SHADOW * self.scale)
            img = img.crop((pad, pad, w - pad, h - pad))
            bg = Image.new("RGBA", img.size, (18, 18, 20, 255))
            x, y, w, h = x + pad, y + pad, img.width, img.height
        bg.alpha_composite(img)
        self._photo = ImageTk.PhotoImage(bg)
        self.canvas.itemconfigure(self._img_id, image=self._photo)
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self._set_region(w, h, notch)

    def _hide_win(self) -> None:
        self.win.withdraw()
        self._shown = False

    # ------------------------------------------------------------ 마우스
    def _local(self, e) -> tuple[float, float]:
        """창 안 좌표 -> 카드 기준 논리 좌표."""
        lx = (e.x_root - self.win.winfo_rootx()) / self.scale
        ly = (e.y_root - self.win.winfo_rooty()) / self.scale
        if self.mode == "popup" and self._layer is not None:
            lx -= R.SHADOW
            ly -= R.SHADOW
        return lx, ly

    def _press(self, e) -> None:
        lx, ly = self._local(e)
        if self.mode == "popup" and lx > self.POP_W - 36 and ly < 42:
            self._drag = None
            self._dock()
            return
        self._drag = (e.x_root, e.y_root, self.x, self.y, False)

    def _motion(self, e) -> None:
        if not self._drag:
            return
        sx, sy, wx, wy, moved = self._drag
        dx, dy = e.x_root - sx, e.y_root - sy
        if self.mode == "notch" and (abs(dx) > 20 or dy > 20):
            # 노치에서 떼어 내기 -> 팝업
            self.mode = "popup"
            if self.state in ("hidden", "hiding"):
                self.state = "idle"
            wx = e.x_root - int(self.POP_W * self.scale) // 2
            wy = max(0, e.y_root - int(20 * self.scale))
            self._drag = (e.x_root, e.y_root, wx, wy, True)
            self.x, self.y = wx, wy
            self._region_key = None
            return
        if self.mode == "popup":
            self.x, self.y = wx + dx, max(0, wy + dy)
            self._drag = (sx, sy, wx, wy, True)

    def _release(self, e) -> None:
        if not self._drag:
            return
        moved = self._drag[4]
        self._drag = None
        if not moved and self.on_tap and self.state in ("speaking", "thinking", "listening"):
            try:
                self.on_tap()
            except Exception:  # noqa: BLE001
                pass
            return
        if self.mode == "popup":
            if moved and self.y <= 6:
                self._dock()  # 화면 맨 위로 올리면 다시 노치로
            else:
                self._save_mode("popup")

    def _double(self, e) -> None:
        self._drag = None
        if self.mode == "popup":
            self._dock()

    def _dock(self) -> None:
        self.mode = "notch"
        self._region_key = None
        self.w, self.h = float(self.NOTCH_W), float(self.NOTCH_H)
        if self.state in ("idle", "hidden", "hiding"):
            self.state = "hiding"
        self._save_mode("notch")

    def _show_popup_idle(self) -> None:
        sw = self.root.winfo_screenwidth()
        pos = self.settings.get("popup_pos") or [sw - int((self.POP_W + 40) * self.scale), int(80 * self.scale)]
        self.x, self.y = int(pos[0]), int(pos[1])
        if self.state in ("hidden", "hiding"):
            self.state = "idle"

    def _save_mode(self, mode: str) -> None:
        self.settings["overlay_mode"] = mode
        if mode == "popup":
            self.settings["popup_pos"] = [self.x, self.y]
        if self.save_settings:
            try:
                self.save_settings(self.settings)
            except Exception:
                pass
