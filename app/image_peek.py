"""사진 미리보기: 물어본 것의 사진을 노치 바로 아래에 크게 띄움.

큰 사진 한 장 + 오른쪽에 작은 사진 두 장 (사진이 적으면 그만큼만),
노치와 같은 검은 둥근 카드에 은은한 그림자, 아래에 흰 굵은 설명.
누르면 닫히고, 정해진 시간(기본 15초)이 지나면 저절로 닫힙니다.

render_peek() 은 그림만 만들어서 테스트할 수 있고(RGBA, 그림자 여백 포함),
Peek 은 Tk 창 (UI 스레드에서만 부름). 윈도우에서는 노치처럼 '레이어드 창'으로
그림 한 장을 그대로 올려서 모서리가 매끈하고 그림자도 진짜 투명하게 보입니다.
"""
from __future__ import annotations

import io
import sys

from PIL import Image, ImageDraw, ImageFilter

import render as R

PAD, GAP, RADIUS = 14, 8, 22
BIG_W, BIG_H, SMALL_W = 300, 225, 150
CAPTION_H = 46
SHADOW_BLUR = 18
GAP_UNDER_NOTCH = 10   # 노치 아래 틈 (논리 px)
KEY = (1, 1, 1)        # 예전 방식(색 빼기 창)에서 투명하게 뺄 색


def _open(b: bytes) -> Image.Image | None:
    try:
        im = Image.open(io.BytesIO(b))
        im.load()
        return im.convert("RGB")
    except Exception:  # noqa: BLE001
        return None


def _cover(im: Image.Image, w: int, h: int) -> Image.Image:
    """빈틈 없이 채우고 남는 쪽은 가운데 기준으로 잘라 냄."""
    f = max(w / im.width, h / im.height)
    im = im.resize((max(w, int(im.width * f + 1)), max(h, int(im.height * f + 1))), Image.LANCZOS)
    x, y = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


def _rounded(im: Image.Image, rad: int) -> Image.Image:
    """4배로 그린 마스크를 줄여서 모서리를 매끈하게."""
    m = Image.new("L", (im.width * 4, im.height * 4), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, m.width - 1, m.height - 1], rad * 4, fill=255)
    out = im.convert("RGBA")
    out.putalpha(m.resize(im.size, Image.LANCZOS))
    return out


def shadow_margin(scale: float = 1.0) -> int:
    """카드 둘레에 그림자가 들어갈 여백 (실제 px)."""
    return int(SHADOW_BLUR * scale) * 3


def _fit(d: ImageDraw.ImageDraw, text: str, font, width: int) -> str:
    if d.textlength(text, font=font) <= width:
        return text
    while len(text) > 1 and d.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text + "…"


def render_peek(images: list[bytes], caption: str = "", scale: float = 1.0) -> Image.Image | None:
    """사진 카드 한 장 (RGBA, 둘레에 shadow_margin 만큼 그림자 여백)."""
    ims = [i for i in (_open(b) for b in images) if i][:3]
    if not ims:
        return None
    s = scale
    pad, gap, rad = int(PAD * s), int(GAP * s), int(RADIUS * s)
    bigw, bigh, smw = int(BIG_W * s), int(BIG_H * s), int(SMALL_W * s)
    cap_h = int(CAPTION_H * s)
    W = pad * 2 + bigw + (gap + smw if len(ims) > 1 else 0)
    H = pad * 2 + bigh + cap_h

    card = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    m = Image.new("L", (W * 2, H * 2), 0)   # 카드 모서리도 매끈하게
    ImageDraw.Draw(m).rounded_rectangle([0, 0, W * 2 - 1, H * 2 - 1], rad * 2, fill=255)
    body = Image.new("RGBA", (W, H), R.CARD)
    body.putalpha(m.resize((W, H), Image.LANCZOS))
    card.alpha_composite(body)
    ImageDraw.Draw(card).rounded_rectangle([0, 0, W - 1, H - 1], rad, outline=R.CARD_LINE,
                                           width=max(1, int(s)))

    card.alpha_composite(_rounded(_cover(ims[0], bigw, bigh), int(14 * s)), (pad, pad))
    x2 = pad + bigw + gap
    if len(ims) == 2:
        card.alpha_composite(_rounded(_cover(ims[1], smw, bigh), int(12 * s)), (x2, pad))
    elif len(ims) == 3:
        smh = (bigh - gap) // 2
        card.alpha_composite(_rounded(_cover(ims[1], smw, smh), int(12 * s)), (x2, pad))
        card.alpha_composite(_rounded(_cover(ims[2], smw, bigh - gap - smh), int(12 * s)), (x2, pad + smh + gap))

    d = ImageDraw.Draw(card)
    tw = W - pad * 2 - int(4 * s)
    title = (caption or "사진").strip()
    d.text((pad + int(2 * s), pad + bigh + int(9 * s)), _fit(d, title, R.font(int(16 * s), True), tw),
           font=R.font(int(16 * s), True), fill=R.FG)
    sub = f"웹 검색 · {len(ims)}장 · 누르면 닫혀요"
    d.text((pad + int(2 * s), pad + bigh + int(30 * s)), _fit(d, sub, R.font(int(12 * s)), tw),
           font=R.font(int(12 * s)), fill=R.SUB)

    # 은은한 그림자 (조금 아래로)
    blur = int(SHADOW_BLUR * s)
    mg = shadow_margin(s)
    sm = Image.new("L", (W + mg * 2, H + mg * 2), 0)
    ImageDraw.Draw(sm).rounded_rectangle([mg, mg + blur // 2, mg + W, mg + H + blur // 2], rad, fill=150)
    sm = sm.filter(ImageFilter.GaussianBlur(max(1, blur)))
    out = Image.new("RGBA", sm.size, (0, 0, 0, 0))
    out.putalpha(sm)
    out.alpha_composite(card, (mg, mg))
    return out


def peek_top(notch_h: float, scale: float) -> int:
    """카드 창의 y (그림자 여백 포함): 노치 바로 아래에 붙게."""
    return int((notch_h + GAP_UNDER_NOTCH) * scale) - shadow_margin(scale)


class Peek:
    """Tk 창 하나. show()/close()/move() 는 Tk 스레드에서."""

    def __init__(self, root):
        import tkinter as tk
        self.root = root
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg="#010101")
        self.label = tk.Label(self.win, bg="#010101", bd=0, highlightthickness=0)
        self.label.pack()
        for w in (self.win, self.label):
            w.bind("<Button-1>", lambda e: self.close())
        self._photo = None
        self._img = None
        self._scale = 1.0
        self._after = None
        self._xy = (0, 0)
        self._layer = None
        self._layer_tried = False

    def _hwnd(self) -> int:
        import ctypes
        self.win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(self.win.winfo_id())
        return hwnd or int(self.win.winfo_id())

    def _setup_layer(self) -> None:
        """윈도우면 처음 한 번 레이어드 창으로 (안 되면 예전 색 빼기 방식)."""
        if self._layer_tried or sys.platform != "win32":
            return
        self._layer_tried = True
        try:
            import ctypes

            from overlay import _Layered
            hwnd = self._hwnd()
            GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW = -20, 0x08000000, 0x00000080
            st = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, st | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
            self._layer = _Layered(hwnd)
        except Exception:  # noqa: BLE001
            self._layer = None
        if self._layer is None:
            self.win.attributes("-transparentcolor", "#010101")

    def _put(self) -> None:
        img, (x, y) = self._img, self._xy
        w, h = img.size
        if self._layer is not None:
            # Tk 쪽 크기도 맞춰야 마우스 누름이 그 범위에서 들어옴
            self.win.geometry(f"{w}x{h}+{x}+{y}")
            if self._layer.push(img, x, y):
                return
            self._layer = None
            if sys.platform == "win32":
                self.win.attributes("-transparentcolor", "#010101")
        from PIL import ImageTk
        # 예전 방식: 그림자는 빼고 카드만, 바깥은 투명하게 뺄 색으로
        mg = shadow_margin(self._scale)
        card = img.crop((mg, mg, w - mg, h - mg))
        bg = Image.new("RGBA", card.size, KEY + (255,))
        bg.paste(card, (0, 0), card.getchannel("A").point(lambda v: 255 if v > 127 else 0))
        self._photo = ImageTk.PhotoImage(bg.convert("RGB"))
        self.label.configure(image=self._photo)
        self.win.geometry(f"{card.width}x{card.height}+{x + mg}+{y + mg}")

    def show(self, images: list[bytes], caption: str, scale: float, top: int, seconds: float = 15) -> bool:
        img = render_peek(images, caption, scale)
        if img is None:
            return False
        self._img, self._scale = img, scale
        self._xy = (self.root.winfo_screenwidth() // 2 - img.width // 2, top)
        self.win.deiconify()
        self._setup_layer()
        self._put()
        self.win.lift()
        self.win.attributes("-topmost", True)
        if self._after:
            self.root.after_cancel(self._after)
        self._after = self.root.after(int(seconds * 1000), self.close)
        return True

    def move(self, top: int) -> None:
        """노치 높이가 바뀌면 따라 내려가거나 올라감."""
        if self._img is None or abs(top - self._xy[1]) < 1:
            return
        self._xy = (self._xy[0], top)
        self._put()

    def close(self) -> None:
        if self._after:
            try:
                self.root.after_cancel(self._after)
            except Exception:  # noqa: BLE001
                pass
            self._after = None
        self.win.withdraw()
        self._photo = None
        self._img = None

    @property
    def visible(self) -> bool:
        return self._img is not None
