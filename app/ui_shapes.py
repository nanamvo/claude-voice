"""설정 창의 모양 규칙 하나 (버튼·입력 칸·스위치·카드·메뉴).

지훈님 요청: 버튼이 동그라미·네모로 섞여 있던 것을 하나로 통일.
- "round"  둥글게: 버튼·입력 칸·스위치·메뉴 선택은 끝이 완전히 둥근 캡슐, 카드는 모서리 16
- "square" 각지게: 윈도우 11 규칙 그대로. 조작하는 것은 모서리 4, 카드는 모서리 8 (스위치·손잡이도 각지게)
모든 조작 요소는 높이 34 로 맞추고, 가장자리는 Pillow 로 4배 크기로 그려 줄여서 계단 없이 매끄럽게 그림.
모양을 바꾸면 열린 창의 모든 요소가 바로 다시 그려짐.
"""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from functools import lru_cache

from PIL import Image, ImageDraw, ImageTk

SHAPES = [("round", "둥글게 (캡슐)"), ("square", "각지게 (윈도우 11)")]
_state = {"shape": "round"}
_live: list = []          # 모양이 바뀌면 다시 그릴 것들
_photos: dict = {}        # PhotoImage 는 참조가 사라지면 그림이 지워져서 보관
SS = 4                    # 4배로 그려서 줄임


def shape() -> str:
    return _state["shape"]


def set_shape(name: str) -> None:
    name = name if name in dict(SHAPES) else "round"
    if name == _state["shape"]:
        return
    _state["shape"] = name
    alive = []
    for fn in _live:
        try:
            fn()
            alive.append(fn)
        except (tk.TclError, KeyError, AttributeError):
            pass
    _live[:] = alive


def live(fn) -> None:
    _live.append(fn)


def radius(h: float, kind: str = "control", px=lambda n: n) -> int:
    """kind: control(버튼·스위치·메뉴) | field(글 쓰는 칸·고르는 칸) | card | bar(얇은 막대) | knob(손잡이)

    둥글게: 누르는 것(버튼·스위치·고르기)은 캡슐, 글 쓰는 칸은 모서리 10, 카드는 16.
    (아하·Gemini 검토: 누르는 것과 쓰는 칸의 모양이 다르면 한눈에 구분돼요)"""
    rnd = shape() == "round"
    if kind == "field":
        return px(10) if rnd else px(4)
    if kind == "card":
        return px(16) if rnd else px(8)
    if kind == "bar":
        return int(h // 2) if rnd else max(1, px(1))
    if kind == "knob":
        return int(h // 2) if rnd else px(3)
    return int(h // 2) if rnd else px(4)


def _rgb(c) -> tuple:
    if isinstance(c, tuple):
        return c[:3]
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


@lru_cache(maxsize=512)
def _corner_set(r: int, fill: str, outline: str, bg: str) -> tuple:
    """반지름 r 원(테두리 1px)을 4조각으로 나눈 그림 (왼위, 오위, 왼아래, 오아래)."""
    n = max(1, r) * 2
    big = Image.new("RGB", (n * SS, n * SS), _rgb(bg))
    d = ImageDraw.Draw(big)
    if outline and outline != fill:
        d.ellipse([0, 0, n * SS - 1, n * SS - 1], fill=_rgb(outline))
        d.ellipse([SS, SS, n * SS - 1 - SS, n * SS - 1 - SS], fill=_rgb(fill))
    else:
        d.ellipse([0, 0, n * SS - 1, n * SS - 1], fill=_rgb(fill))
    im = big.resize((n, n), Image.LANCZOS)
    h = n // 2
    return tuple(im.crop(b) for b in ((0, 0, h, h), (h, 0, n, h), (0, h, h, n), (h, h, n, n)))


def _photo(img: Image.Image, key) -> ImageTk.PhotoImage:
    ph = _photos.get(key)
    if ph is None:
        ph = ImageTk.PhotoImage(img)
        _photos[key] = ph
    return ph


def round_box(cv: tk.Canvas, x0: int, y0: int, x1: int, y1: int, r: int, fill: str, bg: str,
              outline: str = "", tags: str = "") -> None:
    """캔버스에 매끄러운 둥근 상자. 모서리 4개만 그림이고 나머지는 사각형·선이라 크기가 바뀌어도 빠름."""
    x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return
    r = int(max(0, min(r, w // 2, h // 2)))
    oc = outline or fill
    if r >= 1:
        corners = _corner_set(r, fill, oc, bg)
        for i, (cx, cy) in enumerate(((x0, y0), (x1 - r, y0), (x0, y1 - r), (x1 - r, y1 - r))):
            ph = _photo(corners[i], (r, fill, oc, bg, i))
            cv.create_image(cx, cy, image=ph, anchor="nw", tags=tags)
    cv.create_rectangle(x0 + r, y0, x1 - r, y1, fill=fill, outline="", width=0, tags=tags)
    if h - 2 * r > 0:
        cv.create_rectangle(x0, y0 + r, x1, y1 - r, fill=fill, outline="", width=0, tags=tags)
    if oc != fill:
        cv.create_line(x0 + r, y0, x1 - r, y0, fill=oc, tags=tags)
        cv.create_line(x0 + r, y1 - 1, x1 - r, y1 - 1, fill=oc, tags=tags)
        if h - 2 * r > 0:
            cv.create_line(x0, y0 + r, x0, y1 - r, fill=oc, tags=tags)
            cv.create_line(x1 - 1, y0 + r, x1 - 1, y1 - r, fill=oc, tags=tags)


def _bg_of(widget) -> str:
    try:
        return widget.cget("background")
    except tk.TclError:
        pass
    try:
        from tkinter import ttk
        style = widget.cget("style") or widget.winfo_class()
        return ttk.Style(widget).lookup(style, "background") or "#1c1d22"
    except tk.TclError:
        return "#1c1d22"


class RoundButton(tk.Canvas):
    """매끄러운 둥근(또는 각진) 버튼. 마우스·Tab+스페이스/엔터로 누름."""

    def __init__(self, parent, text, command, px, colors: dict, primary=False, font=None):
        self.bgc = _bg_of(parent)
        self.px, self.text, self.command, self.primary, self.c = px, text, command, primary, colors
        self.font = font
        self.H = px(34)
        fnt = tkfont.Font(font=font)
        self.W = max(px(64), int(fnt.measure(text)) + px(32))
        super().__init__(parent, width=self.W, height=self.H, bg=self.bgc, highlightthickness=0, bd=0,
                         takefocus=1, cursor="hand2")
        self._hover = self._down = False
        self.bind("<Enter>", lambda _e: self._set(hover=True))
        self.bind("<Leave>", lambda _e: self._set(hover=False, down=False))
        self.bind("<ButtonPress-1>", lambda _e: (self.focus_set(), self._set(down=True)))
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<space>", self._invoke)
        self.bind("<Return>", self._invoke)
        self.bind("<FocusIn>", lambda _e: self.draw())
        self.bind("<FocusOut>", lambda _e: self.draw())
        live(self.draw)
        self.draw()

    def _set(self, **kw):
        if "hover" in kw:
            self._hover = kw["hover"]
        if "down" in kw:
            self._down = kw["down"]
        self.draw()

    def _release(self, e):
        inside = 0 <= e.x <= self.W and 0 <= e.y <= self.H
        was = self._down
        self._set(down=False)
        if was and inside:
            self._invoke()

    def _invoke(self, _e=None):
        if self.command:
            self.command()
        return "break"

    def invoke(self):
        self._invoke()

    def draw(self):
        c = self.c
        try:
            focus = self.focus_get() is self
        except (tk.TclError, KeyError):
            focus = False
        if self.primary:
            fill = c["accent_down"] if (self._hover or self._down) else c["accent"]
            edge, fg = fill, c.get("accent_fg", "#ffffff")
        else:
            fill = c["btn_down"] if self._down else (c["btn_hover"] if self._hover else c["btn"])
            edge, fg = c["btn_edge"], c["fg"]
        if focus:
            edge = c["focus"] if not self.primary else c.get("pick_edge", "#ffffff")
        self.delete("all")
        round_box(self, 0, 0, self.W, self.H, radius(self.H, "control", self.px), fill, self.bgc, edge)
        self.create_text(self.W / 2, self.H / 2, text=self.text, fill=fg, font=self.font)


class FieldBox(tk.Canvas):
    """입력 칸·선택 칸을 감싸는 둥근 틀. 안의 칸을 pack 하면 이 틀이 대신 놓임."""

    def __init__(self, parent, px, colors: dict, fill_both=False):
        self.bgc = _bg_of(parent)
        self.px, self.c, self.fill_both = px, colors, fill_both
        self.H = px(34)
        super().__init__(parent, height=self.H, bg=self.bgc, highlightthickness=0, bd=0)
        self.child = None
        self._focus = False
        self._win = None
        self.bind("<Configure>", lambda _e: self.draw())
        live(self.draw)

    def pad(self):
        return self.px(10) if not self.fill_both else self.px(8)

    def attach(self, child, natural_w: int | None = None):
        self.child = child
        child.update_idletasks()
        cw = natural_w or child.winfo_reqwidth()
        ch = child.winfo_reqheight()
        if self.fill_both:
            self.H = ch + 2 * self.px(8)
        self.configure(width=cw + 2 * self.pad(), height=self.H)
        self._win = self.create_window(self.pad(), self.H // 2, window=child, anchor="w")
        for ev, v in (("<FocusIn>", True), ("<FocusOut>", False)):
            child.bind(ev, lambda _e, v=v: self._set_focus(v), add="+")
        for m in ("pack", "pack_forget", "pack_configure", "grid", "grid_forget", "grid_configure",
                  "place", "place_forget"):
            setattr(child, m, getattr(self, m))
        self.draw()
        return child

    def _set_focus(self, v):
        self._focus = v
        self.draw()

    def draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1:
            w = int(self.cget("width"))
        if h <= 1:
            h = int(self.cget("height"))
        self.delete("bg")
        edge = self.c["focus"] if self._focus else self.c["border"]
        r = radius(self.H, "field", self.px) if not self.fill_both else radius(self.H, "card", self.px) // 2
        round_box(self, 0, 0, w, h, r, self.c["field"], self.bgc, edge, tags="bg")
        self.tag_lower("bg")
        if self._win is not None:
            p = self.pad()
            self.coords(self._win, p, h // 2)
            if self.fill_both:
                self.itemconfigure(self._win, width=max(1, w - 2 * p), height=max(1, h - 2 * p))
            else:
                self.itemconfigure(self._win, width=max(1, w - 2 * p))


class Segmented(tk.Canvas):
    """두세 개 중 하나 고르기 (예: 둥글게 | 각지게). 고른 칸은 한 단계 밝은 회색 + 얇은 테두리."""

    def __init__(self, parent, options: list[tuple[str, str]], variable: tk.StringVar, px, colors: dict, font=None,
                 on_change=None):
        self.bgc = _bg_of(parent)
        self.opts, self.var, self.px, self.c, self.font, self.on_change = options, variable, px, colors, font, on_change
        fnt = tkfont.Font(font=font)
        self.seg_w = [int(fnt.measure(lab)) + px(32) for _, lab in options]
        self.H = px(34)
        self.W = sum(self.seg_w) + px(4) * 2
        super().__init__(parent, width=self.W, height=self.H, bg=self.bgc, highlightthickness=0, bd=0,
                         takefocus=1, cursor="hand2")
        self.bind("<Button-1>", self._click)
        self.bind("<Left>", lambda _e: self._step(-1))
        self.bind("<Right>", lambda _e: self._step(1))
        self.bind("<FocusIn>", lambda _e: self.draw())
        self.bind("<FocusOut>", lambda _e: self.draw())
        variable.trace_add("write", lambda *_a: self.draw())
        live(self.draw)
        self.draw()

    def _index(self):
        keys = [k for k, _ in self.opts]
        v = self.var.get()
        return keys.index(v) if v in keys else -1   # 다른 줄의 Segmented 가 같은 값을 나눠 쓸 때 (노치 모양 두 줄)

    def _pick(self, i):
        self.var.set(self.opts[i][0])
        if self.on_change:
            self.on_change(self.opts[i][0])

    def _click(self, e):
        self.focus_set()
        x = self.px(4)
        for i, w in enumerate(self.seg_w):
            if x <= e.x < x + w:
                self._pick(i)
                return
            x += w

    def _step(self, d):
        self._pick((self._index() + d) % len(self.opts))
        return "break"

    def draw(self):
        c = self.c
        try:
            focus = self.focus_get() is self
        except (tk.TclError, KeyError):
            focus = False
        self.delete("all")
        round_box(self, 0, 0, self.W, self.H, radius(self.H, "control", self.px), c["field"], self.bgc,
                  c["focus"] if focus else c["border"])
        x, inset, sel = self.px(4), self.px(4), self._index()
        for i, (_k, lab) in enumerate(self.opts):
            w = self.seg_w[i]
            if i == sel:
                hh = self.H - 2 * inset
                round_box(self, x, inset, x + w, self.H - inset, radius(hh, "control", self.px),
                          c.get("pick", c["accent"]), c["field"], c.get("pick_edge", ""))
            self.create_text(x + w / 2, self.H / 2, text=lab, font=self.font,
                             fill=c.get("pick_fg", "#ffffff") if i == sel else c["sub"])
            x += w


def knob_image(d: int, fill: str, bg: str, ring: str = "", square: bool = False, rr: int = 3) -> Image.Image:
    """스위치·슬라이더 손잡이 (동그라미 또는 둥근 네모)."""
    big = Image.new("RGB", (d * SS, d * SS), _rgb(bg))
    dr = ImageDraw.Draw(big)
    box = [0, 0, d * SS - 1, d * SS - 1]
    if square:
        if ring:
            dr.rounded_rectangle(box, radius=rr * SS, fill=_rgb(ring))
            dr.rounded_rectangle([2 * SS, 2 * SS, d * SS - 1 - 2 * SS, d * SS - 1 - 2 * SS],
                                 radius=max(1, rr - 1) * SS, fill=_rgb(fill))
        else:
            dr.rounded_rectangle(box, radius=rr * SS, fill=_rgb(fill))
    else:
        if ring:
            dr.ellipse(box, fill=_rgb(ring))
            dr.ellipse([2 * SS, 2 * SS, d * SS - 1 - 2 * SS, d * SS - 1 - 2 * SS], fill=_rgb(fill))
        else:
            dr.ellipse(box, fill=_rgb(fill))
    return big.resize((d, d), Image.LANCZOS)


def knob(cv: tk.Canvas, cx: float, cy: float, d: int, fill: str, bg: str, ring: str = "", px=lambda n: n) -> None:
    sq = shape() == "square"
    rr = radius(d, "knob", px)
    key = ("knob", d, fill, bg, ring, sq, rr)
    ph = _photos.get(key)
    if ph is None:
        ph = _photo(knob_image(d, fill, bg, ring, sq, rr), key)
    cv.create_image(int(cx - d / 2), int(cy - d / 2), image=ph, anchor="nw")
