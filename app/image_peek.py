"""사진 미리보기: 물어본 것의 사진을 노치 아래에 작게 띄움.

노치와 같은 검은 둥근 카드. 누르면 닫히고, 정해진 시간이 지나면 저절로 닫힙니다.
render_peek() 은 그림만 만들어서 테스트할 수 있고, Peek 은 Tk 창 (UI 스레드에서만 부름).
"""
from __future__ import annotations

import io
import sys

from PIL import Image, ImageDraw

import render as R

PAD, GAP, RADIUS, THUMB_H, CAPTION_H = 10, 8, 18, 150, 26
KEY = (1, 1, 1)   # 창에서 투명하게 뺄 색


def _open(b: bytes) -> Image.Image | None:
    try:
        im = Image.open(io.BytesIO(b))
        im.load()
        return im.convert("RGB")
    except Exception:  # noqa: BLE001
        return None


def render_peek(images: list[bytes], caption: str = "", scale: float = 1.0) -> Image.Image | None:
    ims = [i for i in (_open(b) for b in images) if i][:3]
    if not ims:
        return None
    th = int(THUMB_H * scale)
    pad, gap, rad = int(PAD * scale), int(GAP * scale), int(RADIUS * scale)
    thumbs = []
    for im in ims:
        w = max(1, int(im.width * th / im.height))
        w = min(w, int(th * 1.8))           # 너무 긴 파노라마는 가운데만
        im = im.resize((max(1, int(im.width * th / im.height)), th), Image.LANCZOS)
        if im.width > w:
            x0 = (im.width - w) // 2
            im = im.crop((x0, 0, x0 + w, th))
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, im.width - 1, th - 1], radius=int(10 * scale), fill=255)
        thumbs.append((im, mask))
    cap_h = int(CAPTION_H * scale) if caption else 0
    W = pad * 2 + sum(t[0].width for t in thumbs) + gap * (len(thumbs) - 1)
    H = pad * 2 + th + cap_h
    card = Image.new("RGB", (W, H), KEY)
    d = ImageDraw.Draw(card)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=rad, fill=R.CARD[:3], outline=R.CARD_LINE[:3],
                        width=max(1, int(scale)))
    x = pad
    for im, mask in thumbs:
        card.paste(im, (x, pad), mask)
        x += im.width + gap
    if caption:
        f = R.font(int(13 * scale))
        text = caption
        while d.textlength(text, font=f) > W - pad * 2 and len(text) > 2:
            text = text[:-2] + "…"
        d.text((pad + 2, pad + th + int(5 * scale)), text, font=f, fill=R.SUB[:3])
    return card


class Peek:
    """Tk 창 하나. show()/close() 는 Tk 스레드에서."""

    def __init__(self, root):
        import tkinter as tk
        self.root = root
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg="#010101")
        if sys.platform == "win32":
            self.win.attributes("-transparentcolor", "#010101")
        self.label = tk.Label(self.win, bg="#010101", bd=0, highlightthickness=0)
        self.label.pack()
        self.label.bind("<Button-1>", lambda e: self.close())
        self._photo = None
        self._after = None

    def show(self, images: list[bytes], caption: str, scale: float, top: int, seconds: float = 15) -> bool:
        from PIL import ImageTk
        img = render_peek(images, caption, scale)
        if img is None:
            return False
        self._photo = ImageTk.PhotoImage(img)
        self.label.configure(image=self._photo)
        x = self.root.winfo_screenwidth() // 2 - img.width // 2
        self.win.geometry(f"{img.width}x{img.height}+{x}+{top}")
        self.win.deiconify()
        self.win.lift()
        if self._after:
            self.root.after_cancel(self._after)
        self._after = self.root.after(int(seconds * 1000), self.close)
        return True

    def close(self) -> None:
        if self._after:
            try:
                self.root.after_cancel(self._after)
            except Exception:  # noqa: BLE001
                pass
            self._after = None
        self.win.withdraw()
        self._photo = None

    @property
    def visible(self) -> bool:
        return self._photo is not None
