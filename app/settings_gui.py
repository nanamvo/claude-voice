"""클로드 음성비서 설정 창.

트레이 아이콘 → '설정 열기', 또는 바탕화면 '클로드 비서 설정' 바로가기로 엽니다.
'저장'을 누르면 실행 중인 비서가 새 설정으로 다시 시작합니다.
"""
from __future__ import annotations

import os
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import load_settings, save_settings  # noqa: E402

MODELS = [
    ("claude-opus-5-5", "Opus 5.5 (가장 똑똑함, 기본)"),
    ("claude-sonnet-5-5", "Sonnet 5.5 (빠르고 저렴)"),
    ("claude-haiku-5-5", "Haiku 5.5 (가장 빠르고 가장 저렴)"),
]
import voices as voice_list  # noqa: E402
import ui_shapes as UI  # noqa: E402
import render as R  # noqa: E402

VOICES = voice_list.BASE
STT = [
    ("whisper:base", "빠름 (정확도 보통, 메모리 적게)"),
    ("whisper:small", "보통 (추천)"),
    ("whisper:medium", "정확함 (느림, 메모리 많이)"),
    ("whisper:large-v3-turbo", "가장 정확함 (더 느림, 처음 한 번 1.6GB 받음)"),
    ("whisper:large-v3-turbo-ko", "한국어 특화 터보 (처음 한 번 3.2GB 받음)"),
    ("vosk", "가장 가벼움 (정확도 낮음)"),
]
NOTIFY_VOICE = [("auto", "고른 목소리와 같은 성별 (추천)")] + [
    (v, n.replace(" · PC 안 (인터넷 없이)", "")) for v, n in voice_list.SUPERTONIC]

STOP_WORD = [
    ("auto", "헤드셋이거나 메아리 제거가 켜져 있을 때 (추천)"),
    ("on", "항상 (스피커면 잘못 멈출 수 있어요)"),
    ("off", "끄기 (\"클로드, 그만\"만)"),
]
CONSOLE_URL = "https://platform.claude.com/"
GEMINI_KEY_URL = "https://aistudio.google.com/apikey"
DEEPGRAM_KEY_URL = "https://console.deepgram.com/"
ORDERS = [
    (["claude_pro", "gemini", "claude_api", "gpt", "grok"], "Claude Pro 먼저, 막히면 Gemini (추천)"),
    (["gemini", "claude_pro", "claude_api", "gpt", "grok"], "Gemini 먼저, 막히면 Claude Pro (가장 빠름)"),
    (["claude_api", "gemini", "claude_pro", "gpt", "grok"], "Claude API 먼저 (API 잔액이 있을 때)"),
]
PRO_MODELS = [
    ("haiku", "Haiku (가장 빠름, 추천)"),
    ("sonnet", "Sonnet (더 똑똑함, 조금 느림)"),
    ("opus", "Opus (가장 똑똑함, 가장 느림)"),
]

# ---------- 색·크기 ----------
# 검정 + 은빛 (노치와 같은 결): 채운 흰색은 '저장' 버튼 하나뿐, 상태 색(파랑·초록·금빛)은 로고와 노치 미리보기에만
BG = "#111113"        # 창 바탕
SIDEBAR = "#0e0e10"   # 왼쪽 메뉴 (바탕보다 한 단계 어둡게)
CARD = "#1b1b1f"      # 카드
BORDER = "#303036"    # 1px 머리카락 선
FIELD = "#242429"     # 입력 칸
HOVER = "#18181c"     # 마우스 올림
SEL = "#1e1e23"       # 선택된 메뉴
FG = "#f4f4f5"
SUB = "#a1a1aa"
ACCENT = "#ECEEF2"    # 저장 버튼 (은빛 흰색, 글자는 검정)
ACCENT_DOWN = "#d2d4da"
ACCENT_FG = "#111113"
SILVER = "#c8c8d0"    # 선택 표시 막대·포커스
ON_TRACK = "#d4d4da"  # 켜진 스위치·슬라이더 (밝은 은빛, 손잡이는 검정)
ON_TRACK_HOVER = "#e4e4ea"
TRACK_OFF = "#2c2c32"
PICK = "#303038"      # 고른 칸 (한 단계 밝은 회색 + 1px 테두리)
PICK_EDGE = "#666670"
PICK_LIST = "#34343c" # 목록에서 고른 줄
COLORS = {"accent": ACCENT, "accent_down": ACCENT_DOWN, "accent_fg": ACCENT_FG, "btn": "#222227",
          "btn_hover": "#2a2a30", "btn_down": "#1c1c21", "btn_edge": "#3a3a41", "fg": FG, "sub": SUB,
          "field": FIELD, "border": BORDER, "focus": "#8a8a94", "pick": PICK, "pick_edge": PICK_EDGE,
          "pick_fg": FG}

# 로고 = 노치의 '빛 실' (대답할 때 금빛). 크기는 논리 px
LOGO_W, LOGO_H = 46, 26
PREVIEW_GROW = 1.1   # 설정 창 노치 미리보기가 실제로 커지는 한도 (카드 폭 때문)
LOGO_T = 1.1        # 처음 모양 (지난 시안 C 와 같은 순간)
LOGO_FPS = 20       # 로고는 계속 천천히 흐름. 한 장에 1ms 정도라 가벼움
LOGO_PACE = 0.45    # 실제 노치보다 느리게 (눈에 거슬리지 않게)


def _hex_ref(c: str) -> int:
    """'#rrggbb' → 윈도우 COLORREF (0x00BBGGRR)."""
    r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
    return r | (g << 8) | (b << 16)


def dark_title_bar(root, caption: str, text: str, border: str) -> bool:
    """윈도우 제목 표시줄(맨 위 흰 띠)을 창과 같은 어두운 색으로. 윈도우 11 은 색까지, 10 은 어두운 모드만."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        dwm = ctypes.windll.dwmapi

        def put(attr, val):
            v = wintypes.DWORD(val)
            return dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), wintypes.DWORD(attr), ctypes.byref(v),
                                             ctypes.sizeof(v)) == 0
        ok = put(20, 1) or put(19, 1)              # DWMWA_USE_IMMERSIVE_DARK_MODE (예전 윈도우 10 은 19)
        put(35, _hex_ref(caption))                 # DWMWA_CAPTION_COLOR (윈도우 11)
        put(36, _hex_ref(text))                    # DWMWA_TEXT_COLOR
        put(34, _hex_ref(border))                  # DWMWA_BORDER_COLOR
        # 이미 그려진 제목 표시줄을 새 색으로 다시 그리게 함
        ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
        return ok
    except Exception:  # noqa: BLE001  색을 못 바꿔도 창은 열려야 함
        return False


def logo_image(t: float = LOGO_T, scale: float = 1.0, bg=None):
    """설정 창 왼쪽 위 로고: notch_fx 의 진짜 빛 실을 그려서 가로로 길게 잘라 바탕에 얹음."""
    from PIL import Image
    import notch_fx
    bg = bg or SIDEBAR
    size = 30
    ss = max(2.0, LOGO_W * scale / (size * 1.5) + 1)   # 잘라낸 폭이 화면 크기보다 크게 → 늘리지 않고 줄이기만 (매끈함)
    img = notch_fx.draw("strands", "speaking", 0.5, t, size, ss=ss)
    R = size * ss * 0.5
    cx, cy = img.width / 2, img.height / 2
    span = min(img.width * 0.48, R * 1.45)
    box = (int(cx - span - R * 0.08), int(cy - R * 0.62), int(cx + span + R * 0.08), int(cy + R * 0.62))
    img = img.crop(box)
    W, H = max(4, int(round(LOGO_W * scale))), max(4, int(round(LOGO_H * scale)))
    img = img.convert("RGBa").resize((W, H), Image.LANCZOS).convert("RGBA")
    rgb = tuple(int(bg[i:i + 2], 16) for i in (1, 3, 5))
    out = Image.new("RGBA", (W, H), rgb + (255,))
    out.alpha_composite(img)
    return out.convert("RGB")


PAGE_INFO = {
    "기본": ("", "이름, 화면 표시, 자동 실행, 알림을 정해요."),
    "대답 AI": ("", "질문에 대답할 AI 와 그 순서를 정해요."),
    "목소리·마이크": ("", "마이크, 호출어, 목소리, 대답 도중 멈추기를 정해요."),
    "받아쓰기": ("", "말을 글로 바꾸는 방식과 맞춤 학습을 정해요."),
    "어디서든": ("\ue774", "휴대폰·웹에서 이 PC 에 일을 시킬 수 있게 서버에 붙어요."),
    "앱·게임": ("", "\"마크 켜줘\"처럼 부를 앱과 게임을 정해요."),
    "배운 명령": ("", "말로 가르친 명령을 보고 지워요."),
}


def _font(size=10, bold=False):
    import tkinter.font as tkfont
    fams = set(tkfont.families())
    for f in ("Pretendard", "Malgun Gothic", "맑은 고딕", "Noto Sans CJK KR", "Noto Sans KR"):
        if f in fams:
            return (f, size, "bold" if bold else "normal")
    return ("TkDefaultFont", size, "bold" if bold else "normal")


def _icon_font():
    import tkinter.font as tkfont
    fams = set(tkfont.families())
    for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if f in fams:
            return f
    return None


def _round_rect(cv, x0, y0, x1, y1, r, **kw):
    r = max(0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
           x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


def _bg_of(widget) -> str:
    """위젯 바탕색 (tk 위젯은 그대로, ttk 위젯은 스타일에서)."""
    try:
        return widget.cget("background")
    except tk.TclError:
        pass
    try:
        style = widget.cget("style") or widget.winfo_class()
        return ttk.Style(widget).lookup(style, "background") or CARD
    except tk.TclError:
        return CARD


def voice_status_text(chosen: str) -> str:
    """'지금 실제로 쓰는 목소리' 한 줄 (마지막으로 말할 때 기록한 것)."""
    try:
        import json
        import voices
        from config import data_dir
        d = json.loads((data_dir() / "voice_status.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return ""
    if d.get("chosen") != chosen:
        return "새로 고른 목소리는 다음에 말할 때부터 써요."
    used = d.get("used", "")
    if used == chosen or not d.get("reason"):
        line = f"지금 실제로 쓰는 목소리: {voices.name_of(used)} (고르신 그대로)"
    else:
        line = f"지금 실제로 쓰는 목소리: {voices.name_of(used)} (고르신 목소리는 {d['reason']} 대신 쓰는 중)"
    if d.get("notify") and d["notify"] != used:
        line += f"\n알림은 {voices.name_of(d['notify'])} 목소리로 읽어요."
    return line


class Toggle(tk.Frame):
    """윈도우 11 스타일 켜기/끄기 스위치. 글자를 눌러도 바뀌고, Tab 으로 와서 스페이스로도 바뀜."""

    def __init__(self, parent, text, variable, px):
        bg = _bg_of(parent)
        super().__init__(parent, bg=bg, takefocus=1, highlightthickness=0, cursor="hand2")
        self.var = variable
        self.px = px
        self.W, self.H, self.M = px(40), px(22), px(3)
        self._hover = False
        self.cv = tk.Canvas(self, width=self.W + 2 * self.M, height=self.H + 2 * self.M, bg=bg,
                            highlightthickness=0, bd=0, cursor="hand2")
        self.cv.pack(side="left")
        self.lb = tk.Label(self, text=text, bg=bg, fg=FG, font=_font(10), anchor="w", justify="left",
                           cursor="hand2")
        self.lb.pack(side="left", padx=(px(8), 0), pady=px(4))
        for w in (self, self.cv, self.lb):
            w.bind("<Button-1>", self.flip)
            w.bind("<Enter>", lambda _e: self._set_hover(True))
            w.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<space>", self.flip)
        self.bind("<Return>", self.flip)
        self.bind("<FocusIn>", lambda _e: self.draw())
        self.bind("<FocusOut>", lambda _e: self.draw())
        variable.trace_add("write", lambda *_a: self.draw())
        UI.live(self.draw)
        self.draw()

    def _set_hover(self, v):
        self._hover = v
        self.draw()

    def flip(self, _e=None):
        self.var.set(not bool(self.var.get()))
        self.focus_set()
        return "break"

    def draw(self):
        try:
            on = bool(self.var.get())
            focus = self.focus_get() is self
        except (tk.TclError, KeyError):
            return
        c, W, H, m = self.cv, self.W, self.H, self.M
        c.delete("all")
        bg = self.cget("bg")
        if on:
            track, edge, kn = (ON_TRACK_HOVER if self._hover else ON_TRACK), "", "#0c0c0e"
        else:
            track, edge, kn = ("#34343b" if self._hover else TRACK_OFF), "#6a6a74", "#a0a0a8"   # 테두리 대비 3:1 이상
        if focus:
            UI.round_box(c, 0, 0, W + 2 * m, H + 2 * m, UI.radius(H + 2 * m, "control", self.px), bg, bg,
                         COLORS["focus"])
        UI.round_box(c, m, m, m + W, m + H, UI.radius(H, "control", self.px), track, bg, edge or track)
        inset = max(3, H // 6)
        d = H - 2 * inset
        cx = m + W - inset - d / 2 if on else m + inset + d / 2
        UI.knob(c, cx, m + H / 2, d, kn, track, px=self.px)


class Slider(tk.Canvas):
    """둥근 막대 + 동그란 손잡이. 끌거나 누르거나, Tab 으로 와서 ← → 로 움직임."""

    def __init__(self, parent, from_, to, variable, length, px):
        bg = _bg_of(parent)
        self.H = px(24)
        super().__init__(parent, width=length, height=self.H, bg=bg, highlightthickness=0, bd=0,
                         takefocus=1, cursor="hand2")
        self.lo, self.hi, self.var, self.L, self.px = float(from_), float(to), variable, length, px
        self._hover = False
        self.R = px(8)
        for ev in ("<Button-1>", "<B1-Motion>"):
            self.bind(ev, self._drag)
        self.bind("<Left>", lambda _e: self._nudge(-1))
        self.bind("<Right>", lambda _e: self._nudge(1))
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<FocusIn>", lambda _e: self.draw())
        self.bind("<FocusOut>", lambda _e: self.draw())
        variable.trace_add("write", lambda *_a: self.draw())
        UI.live(self.draw)
        self.draw()

    def _set_hover(self, v):
        self._hover = v
        self.draw()

    def _xs(self):
        return self.R + 2, self.L - self.R - 2

    def _drag(self, e):
        x0, x1 = self._xs()
        f = min(1.0, max(0.0, (e.x - x0) / max(1, x1 - x0)))
        self.var.set(round(self.lo + f * (self.hi - self.lo), 3))
        self.focus_set()

    def _nudge(self, d):
        step = (self.hi - self.lo) / 20
        v = min(self.hi, max(self.lo, float(self.var.get()) + d * step))
        self.var.set(round(v, 3))
        return "break"

    def draw(self):
        try:
            v = float(self.var.get())
            focus = self.focus_get() is self
        except (tk.TclError, KeyError, ValueError):
            return
        x0, x1 = self._xs()
        f = min(1.0, max(0.0, (v - self.lo) / ((self.hi - self.lo) or 1)))
        x = x0 + f * (x1 - x0)
        cy, t = self.H / 2, max(2, self.px(4)) // 2
        self.delete("all")
        bg = self.cget("bg")
        rb = UI.radius(2 * t, "bar", self.px)
        UI.round_box(self, x0, int(cy - t), x1, int(cy + t), rb, TRACK_OFF, bg)
        if x > x0 + 2:
            UI.round_box(self, x0, int(cy - t), int(x), int(cy + t), rb, ON_TRACK, bg)
        d = 2 * self.R - (0 if self._hover or focus else 2)
        UI.knob(self, x, cy, d, "#ffffff", bg, ring=COLORS["focus"] if focus else "", px=self.px)


class SideNav:
    """왼쪽 메뉴. 예전 ttk.Notebook 과 같은 이름(add·tabs·select·tab)으로 쓸 수 있게 만듦."""

    def __init__(self, win, holder, content):
        self.win = win
        self.holder = holder
        self.content = content
        self._items: dict[str, dict] = {}
        self._order: list[str] = []
        self._cur = ""
        self._icon_font = _icon_font()

    def add(self, frame, text=""):
        tid = str(frame)
        px = self.win.px
        row = tk.Canvas(self.holder, bg=SIDEBAR, height=px(38), highlightthickness=0, bd=0, takefocus=1,
                        cursor="hand2")
        row.pack(fill="x", padx=px(10), pady=px(1))
        item = {"frame": frame, "text": text, "row": row, "hover": False}
        self._items[tid] = item
        self._order.append(tid)
        row.bind("<Button-1>", lambda _e, t=tid: (self.select(t), self._items[t]["row"].focus_set()))
        row.bind("<Enter>", lambda _e, t=tid: self._hover(t, True))
        row.bind("<Leave>", lambda _e, t=tid: self._hover(t, False))
        row.bind("<Configure>", lambda _e, t=tid: self._paint(t))
        row.bind("<Up>", lambda _e, t=tid: self._step(t, -1))
        row.bind("<Down>", lambda _e, t=tid: self._step(t, 1))
        row.bind("<FocusIn>", lambda _e, t=tid: self._paint(t))
        row.bind("<FocusOut>", lambda _e, t=tid: self._paint(t))
        UI.live(lambda t=tid: self._paint(t))
        if not self._cur:
            self.select(tid)
        else:
            self._paint(tid)

    def tabs(self):
        return tuple(self._order)

    def select(self, tab_id=None):
        if tab_id is None:
            return self._cur
        tid = str(tab_id)
        if tid not in self._items:
            raise tk.TclError(f"no such page {tid}")
        if self._cur and self._cur != tid:
            self._items[self._cur]["frame"].pack_forget()
        old, self._cur = self._cur, tid
        self._items[tid]["frame"].pack(fill="both", expand=True)
        for t in {old, tid} - {""}:
            self._paint(t)
        self.win._on_page(self._items[tid]["text"])
        return None

    def tab(self, tab_id, option=None):
        it = self._items[str(tab_id)]
        return it["text"] if option == "text" else {"text": it["text"]}

    def _step(self, tid, d):
        i = (self._order.index(tid) + d) % len(self._order)
        t = self._order[i]
        self.select(t)
        self._items[t]["row"].focus_set()
        return "break"

    def _hover(self, tid, v):
        self._items[tid]["hover"] = v
        self._paint(tid)

    def _paint(self, tid):
        it = self._items.get(tid)
        if not it:
            return
        px = self.win.px
        sel = tid == self._cur
        c = it["row"]
        try:
            focus = c.focus_get() is c
        except (tk.TclError, KeyError):
            focus = False
        w, h = c.winfo_width(), int(c.cget("height"))
        if w <= 1:
            w = px(192)
        c.delete("all")
        if sel or it["hover"] or focus:
            UI.round_box(c, 0, 0, w, h, UI.radius(h, "control", px), SEL if sel else HOVER, SIDEBAR,
                         COLORS["focus"] if focus and not sel else "")
        if sel:   # 왼쪽 2px 은빛 막대 하나로만 표시
            bh = px(16)
            bw = max(2, px(2))
            UI.round_box(c, px(9), (h - bh) // 2, px(9) + bw, (h + bh) // 2, UI.radius(bw, "bar", px), SILVER,
                         SEL)
        c.create_text(px(22), h / 2, text=it["text"], anchor="w", font=_font(10, sel),
                      fill=FG if sel or focus else SUB)


class SettingsWindow:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.s = load_settings()
        try:
            self._scale = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
        except tk.TclError:
            self._scale = 1.0
        root.title("클로드 음성비서 설정")
        root.configure(bg=BG)
        px = self.px
        h = min(px(700), max(px(480), root.winfo_screenheight() - px(100)))
        root.geometry(f"{px(900)}x{h}")
        root.minsize(px(720), px(460))
        self._pages: dict[str, tk.Canvas] = {}
        UI._state["shape"] = self.s.get("ui_shape", "round") if self.s.get("ui_shape") in dict(UI.SHAPES) else "round"
        self._style()

        # 왼쪽 메뉴
        side = tk.Frame(root, bg=SIDEBAR, width=px(212))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(root, bg=BORDER, width=1).pack(side="left", fill="y")
        brand = tk.Frame(side, bg=SIDEBAR)
        brand.pack(fill="x", padx=px(18), pady=(px(22), px(4)))
        # 로고: 노치와 같은 '빛 실' 세 가닥 (지난 시안 C 모양). 창을 열 때·마우스를 올릴 때만 잠깐 일렁이고 멈춤
        self._logo = tk.Canvas(brand, width=px(LOGO_W), height=px(LOGO_H), bg=SIDEBAR, highlightthickness=0, bd=0)
        self._logo.pack(side="left")
        self._logo_img = None
        self._logo_job = None
        self._logo_t0 = None
        self._logo_tick()
        tk.Label(brand, text="클로드 비서", bg=SIDEBAR, fg=FG, font=_font(12, True)).pack(side="left",
                                                                                     padx=(px(8), 0))
        # 부제는 로고 아래 한 줄 전체를 씀 (로고 옆에 두면 폭이 모자라 잘림)
        tk.Label(side, text="\"클로드\" 하고 부르면 깨어나요", bg=SIDEBAR, fg=SUB, font=_font(8),
                 anchor="w").pack(fill="x", padx=px(22), pady=(0, px(16)))
        nav = tk.Frame(side, bg=SIDEBAR)
        nav.pack(fill="x")

        # 오른쪽: 제목(고정) · 내용(스크롤) · 아래 버튼(고정)
        main = tk.Frame(root, bg=BG)
        main.pack(side="left", fill="both", expand=True)
        bar = tk.Frame(main, bg=BG)
        bar.pack(side="bottom", fill="x")
        tk.Frame(main, bg=BORDER, height=1).pack(side="bottom", fill="x")
        head = tk.Frame(main, bg=BG)
        head.pack(fill="x", padx=px(28), pady=(px(24), px(14)))
        self.l_title = tk.Label(head, text="", bg=BG, fg=FG, font=_font(17, True))
        self.l_title.pack(anchor="w")
        self.l_sub = tk.Label(head, text="", bg=BG, fg=SUB, font=_font(10))
        self.l_sub.pack(anchor="w", pady=(px(2), 0))
        body = tk.Frame(main, bg=BG)
        body.pack(fill="both", expand=True)

        self.nb = SideNav(self, nav, body)
        nb = self.nb
        self._tab_basic(nb)
        self._tab_ai(nb)
        self._tab_voice(nb)
        self._tab_stt(nb)
        self._tab_server(nb)
        self._tab_apps(nb)
        self._tab_learned(nb)
        self._wheel_setup()

        inner = tk.Frame(bar, bg=BG)
        inner.pack(fill="x", padx=px(28), pady=px(14))
        self._btn(inner, "저장하고 적용", self.save, primary=True).pack(side="right")
        self._btn(inner, "닫기", root.destroy).pack(side="right", padx=px(8))
        self._btn(inner, "업데이트 확인", self._update_click).pack(side="left")
        try:
            import updater
            ver = updater.current_version()
        except Exception:  # noqa: BLE001
            ver = "?"
        self.l_upd = tk.Label(inner, text=f"버전 {ver}", fg=SUB, bg=BG, font=_font(9))
        self.l_upd.pack(side="left", padx=px(10))
        self._window_chrome()
        root.bind("<Control-s>", lambda _e: self.save())
        root.bind("<Escape>", lambda _e: root.destroy())

    def _window_chrome(self):
        """제목 표시줄을 어둡게 + 창 아이콘을 비서 아이콘으로 (기본 깃털 대신)."""
        try:
            import install_tools
            ico = install_tools._icon()
            if ico and sys.platform == "win32":
                self.root.iconbitmap(default=ico)
        except Exception:  # noqa: BLE001
            pass
        dark_title_bar(self.root, SIDEBAR, FG, BORDER)
        self.root.after(200, lambda: dark_title_bar(self.root, SIDEBAR, FG, BORDER))   # 처음 그려진 뒤 한 번 더

    def px(self, n: float) -> int:
        """화면 배율(125%, 150% …)에 맞춘 픽셀."""
        return int(round(n * self._scale))

    def _logo_tick(self):
        """로고 빛 실을 계속 천천히 흐르게 함. 창이 내려가 있거나 안 보이면 그리지 않고 쉼."""
        import time
        try:
            shown = self.root.state() != "iconic" and bool(self._logo.winfo_viewable())
        except tk.TclError:
            return
        now = time.monotonic()
        if self._logo_t0 is None:
            self._logo_t0 = now
        try:
            import motion
            calm = motion.reduced(self.s)
        except Exception:  # noqa: BLE001
            calm = False
        if calm:    # 윈도우에서 애니메이션을 껐으면 로고는 멈춘 그림 한 장
            if self._logo_img is None:
                self._logo_draw(LOGO_T)
            shown = False
        elif shown or self._logo_img is None:
            self._logo_draw(LOGO_T + (now - self._logo_t0) * LOGO_PACE)
        try:
            self._logo_job = self.root.after(int(1000 / LOGO_FPS) if shown else 500, self._logo_tick)
        except tk.TclError:
            pass

    def _logo_draw(self, t: float):
        from PIL import ImageTk
        try:
            ph = ImageTk.PhotoImage(logo_image(t, self._scale))
            self._logo.delete("all")
            self._logo.create_image(self.px(LOGO_W) // 2, self.px(LOGO_H) // 2, image=ph, anchor="center")
            self._logo_img = ph
        except Exception:  # noqa: BLE001  로고가 안 그려져도 설정 창은 열려야 함
            pass

    def _on_page(self, text):
        self.l_title.configure(text=text)
        self.l_sub.configure(text=PAGE_INFO.get(text, ("", ""))[1])

    # ---------- 스크롤 ----------
    def _page(self, nb, title):
        """메뉴 한 칸: 내용이 창보다 길면 세로로 스크롤 (마우스 휠 포함)."""
        outer = tk.Frame(nb.content, bg=BG)
        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0, bd=0, yscrollincrement=20)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview, style="Dark.Vertical.TScrollbar")
        inner = tk.Frame(canvas, bg=BG)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)

        def refresh(_e=None):
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), max(inner.winfo_reqheight(), 1)))
            if inner.winfo_reqheight() > canvas.winfo_height() + 1:
                if not sb.winfo_ismapped():
                    sb.pack(side="right", fill="y", before=canvas, padx=(0, self.px(4)), pady=self.px(4))
            else:
                if sb.winfo_ismapped():
                    sb.pack_forget()
                canvas.yview_moveto(0)

        inner.bind("<Configure>", refresh)
        canvas.bind("<Configure>", lambda e: (canvas.itemconfigure(win, width=e.width), refresh()))
        self._pages[str(outer)] = canvas
        nb.add(outer, text=title)
        return inner

    def _wheel_setup(self):
        # 콤보 상자·숫자 상자는 휠로 값이 바뀌지 않게 하고, 그 대신 페이지가 내려가게
        for cls in ("TCombobox", "TSpinbox"):
            for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                try:
                    self.root.unbind_class(cls, ev)
                except tk.TclError:
                    pass
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.root.bind_all(ev, self._on_wheel, add="+")

    def _on_wheel(self, e):
        w = e.widget
        try:
            if isinstance(w, str) or w.winfo_toplevel() is not self.root:
                return None
            if w.winfo_class() in ("Treeview", "Listbox", "Text"):
                return None   # 목록은 목록 자체가 스크롤
        except (tk.TclError, AttributeError, KeyError):
            return None
        canvas = self._pages.get(self.nb.select())
        if canvas is None:
            return None
        top, bottom = canvas.yview()
        if top <= 0 and bottom >= 1:
            return None
        if getattr(e, "num", None) == 4:
            step = -1
        elif getattr(e, "num", None) == 5:
            step = 1
        else:
            step = -1 if e.delta > 0 else 1
            step *= max(1, abs(int(e.delta)) // 120)
        canvas.yview_scroll(step * 3, "units")
        return "break"

    # ---------- 공통 ----------
    def _style(self):
        px = self.px
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=CARD, foreground=FG, fieldbackground=FIELD, font=_font(10),
                     bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD, troughcolor=FIELD,
                     focuscolor=COLORS["focus"], selectbackground=PICK_LIST, selectforeground=FG)
        st.configure("TFrame", background=CARD)
        st.configure("TLabel", background=CARD, foreground=FG)
        st.configure("Sub.TLabel", background=CARD, foreground=SUB, font=_font(9))
        st.configure("CardTitle.TLabel", background=CARD, foreground=FG, font=_font(11, True))
        st.configure("TCheckbutton", background=CARD, foreground=FG)
        st.map("TCheckbutton", background=[("active", CARD)])
        for name in ("TCombobox", "TEntry", "TSpinbox"):
            st.configure(name, fieldbackground=FIELD, background=FIELD, foreground=FG, arrowcolor=SUB,
                         bordercolor=BORDER, lightcolor=FIELD, darkcolor=FIELD, insertcolor=FG,
                         padding=(px(8), px(5)))
            st.map(name, fieldbackground=[("readonly", FIELD), ("disabled", CARD)],
                   foreground=[("readonly", FG), ("disabled", SUB)],
                   bordercolor=[("focus", COLORS["focus"]), ("hover", "#3a3a41")],
                   lightcolor=[("focus", FIELD)], darkcolor=[("focus", FIELD)],
                   selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", FG)],
                   arrowcolor=[("hover", FG)])
        for name in ("Field.TCombobox", "Field.TSpinbox"):
            # 둥근 틀(ui_shapes.FieldBox) 안에 들어가는 칸: 자기 테두리 없이
            st.configure(name, fieldbackground=FIELD, background=FIELD, foreground=FG, arrowcolor=SUB,
                         bordercolor=FIELD, lightcolor=FIELD, darkcolor=FIELD, insertcolor=FG,
                         padding=(0, px(2)), borderwidth=0, relief="flat", arrowsize=px(12))
            st.map(name, fieldbackground=[("readonly", FIELD), ("disabled", CARD)],
                   foreground=[("readonly", FG), ("disabled", SUB)],
                   bordercolor=[("focus", FIELD), ("hover", FIELD)],
                   lightcolor=[("focus", FIELD)], darkcolor=[("focus", FIELD)],
                   selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", FG)],
                   arrowcolor=[("hover", FG)])
        self.root.option_add("*TCombobox*Listbox.background", FIELD)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", PICK_LIST)
        self.root.option_add("*TCombobox*Listbox.selectForeground", FG)
        self.root.option_add("*TCombobox*Listbox.font", _font(10))
        self.root.option_add("*TCombobox*Listbox.borderWidth", 0)
        st.configure("Treeview", background=FIELD, fieldbackground=FIELD, foreground=FG, rowheight=px(30),
                     bordercolor=BORDER, lightcolor=FIELD, darkcolor=FIELD)
        st.map("Treeview", background=[("selected", PICK_LIST)], foreground=[("selected", FG)])
        st.configure("Treeview.Heading", background=SEL, foreground=SUB, relief="flat",
                     bordercolor=BORDER, lightcolor=SEL, darkcolor=SEL, padding=(px(8), px(6)))
        st.map("Treeview.Heading", background=[("active", HOVER)])
        st.configure("Horizontal.TScale", background=ON_TRACK, troughcolor=TRACK_OFF, bordercolor=CARD,
                     lightcolor=ON_TRACK, darkcolor=ON_TRACK, gripcount=0)
        st.map("Horizontal.TScale", background=[("active", ON_TRACK_HOVER)])
        st.layout("Dark.Vertical.TScrollbar", [
            ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
                ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        st.configure("Dark.Vertical.TScrollbar", background="#36363d", troughcolor=BG, bordercolor=BG,
                     lightcolor="#36363d", darkcolor="#36363d", arrowsize=px(8), gripcount=0)
        st.map("Dark.Vertical.TScrollbar", background=[("active", "#47474f"), ("pressed", "#55555e")])
        st.configure("Vertical.TScrollbar", background="#36363d", troughcolor=FIELD, bordercolor=FIELD,
                     lightcolor="#36363d", darkcolor="#36363d", arrowcolor=SUB)

    def _btn(self, parent, text, cmd, primary=False):
        return UI.RoundButton(parent, text, cmd, self.px, COLORS, primary=primary, font=_font(10, primary))

    def _entry(self, parent, value="", show=None, width=40, textvariable=None):
        box = UI.FieldBox(parent, self.px, COLORS)
        e = tk.Entry(box, bg=FIELD, fg=FG, insertbackground=FG, relief="flat", width=width, bd=0,
                     font=_font(10), show=show or "", highlightthickness=0,
                     disabledbackground=FIELD, selectbackground=PICK_LIST, selectforeground=FG)
        if textvariable is not None:
            e.configure(textvariable=textvariable)
        else:
            e.insert(0, value)
        return box.attach(e)

    def _boxed(self, parent, make, fill_both=False):
        """ttk 칸(선택 칸·숫자 칸·목록)을 둥근 틀에 넣음. make(틀) 이 안쪽 위젯을 만들어 돌려줌."""
        box = UI.FieldBox(parent, self.px, COLORS, fill_both=fill_both)
        return box.attach(make(box))

    def _check(self, parent, text, variable):
        return Toggle(parent, text, variable, self.px)

    def _card(self, parent, pad=None):
        """둥근 모서리 카드. 안쪽 틀을 돌려줌."""
        px = self.px
        pad = px(18) if pad is None else pad
        holder = tk.Canvas(parent, bg=_bg_of(parent), highlightthickness=0, bd=0, height=px(40))
        holder.pack(fill="x", padx=(px(28), px(20)), pady=(0, px(12)))
        body = ttk.Frame(holder)
        win = holder.create_window(pad, pad, window=body, anchor="nw")
        state = {"w": 0, "h": 0}

        def redraw(_e=None):
            w = holder.winfo_width()
            h = body.winfo_reqheight() + 2 * pad
            if h != state["h"]:
                holder.configure(height=h)
            holder.itemconfigure(win, width=max(1, w - 2 * pad))
            if (w, h) != (state["w"], state["h"]):
                state.update(w=w, h=h)
                holder.delete("bg")
                UI.round_box(holder, 0, 0, w, h, UI.radius(h, "card", px), CARD, _bg_of(parent), BORDER, tags="bg")
                holder.tag_lower("bg")

        def again():
            state.update(w=0, h=-1)
            redraw()
        UI.live(again)
        body.bind("<Configure>", redraw)
        holder.bind("<Configure>", redraw)
        return body

    def _row(self, parent, label, hint=None):
        card = self._card(parent)
        ttk.Label(card, text=label, style="CardTitle.TLabel").pack(anchor="w")
        if hint:
            h = ttk.Label(card, text=hint, style="Sub.TLabel", wraplength=self.px(540), justify="left")
            h.pack(anchor="w", pady=(self.px(3), 0))
            card.bind("<Configure>", lambda e, lab=h: lab.configure(wraplength=max(200, e.width - 4)), add="+")
        body = ttk.Frame(card)
        body.pack(fill="x", pady=(self.px(10), 0))
        return body

    def _combo(self, parent, pairs, current, width=38):
        labels = [p[1] for p in pairs]
        idx = next((i for i, p in enumerate(pairs) if p[0] == current), 0)

        def make(box):
            cb = ttk.Combobox(box, values=labels, state="readonly", width=width, style="Field.TCombobox")
            cb.current(idx)
            return cb
        return self._boxed(parent, make)

    @staticmethod
    def _combo_value(cb, pairs):
        i = cb.current()
        return pairs[i][0] if i >= 0 else pairs[0][0]

    # ---------- 기본 ----------
    def _tab_basic(self, nb):
        t = self._page(nb, "기본")

        r = self._row(t, "부르는 이름", "제가 부를 때 쓰는 이름이에요. 비워 두면 이름 없이 말해요.")
        self.e_name = self._entry(r, self.s.get("user_name", ""), width=20)
        self.e_name.pack(anchor="w")

        r = self._row(t, "Claude API 키 (없어도 돼요)",
                      "콘솔 API 는 claude.ai 구독과 따로 쓴 만큼 요금이 나와요. 잔액이 없으면 비워 두세요. "
                      "'대답 AI' 탭의 Gemini 무료 키나 Claude Pro 구독으로 대답할 수 있어요.")
        row = ttk.Frame(r)
        row.pack(fill="x")
        self.e_key = self._entry(row, self.s.get("anthropic_api_key", ""), show="•", width=42)
        self.e_key.pack(side="left")
        self._btn(row, "보기", self._toggle_key).pack(side="left", padx=6)
        self._btn(row, "키 만들러 가기", lambda: webbrowser.open(CONSOLE_URL)).pack(side="left")

        r = self._row(t, "Claude 모델")
        self.cb_model = self._combo(r, MODELS, self.s.get("claude_model", "claude-opus-5-5"))
        self.cb_model.pack(anchor="w")
        self.v_web = tk.BooleanVar(value=bool(self.s.get("claude_web_search", True)))
        self._check(r, "필요하면 인터넷 검색해서 답하기 (날씨·뉴스 등)", self.v_web).pack(anchor="w", pady=(6, 0))
        self.v_fast = tk.BooleanVar(value=bool(self.s.get("claude_fast", False)))
        self._check(r, "빠른 모드 (Opus 5.5 대답이 더 빨라지지만 요금이 2배)", self.v_fast).pack(anchor="w")

        r = self._row(t, "화면 표시", "부르면 주 모니터 위쪽 가운데에 작은 노치로 떠요. 마우스로 끌어 내리면 작은 팝업 창으로 떨어져요.")
        self.v_overlay = tk.BooleanVar(value=bool(self.s.get("show_overlay", True)))
        self._check(r, "노치 표시하기", self.v_overlay).pack(anchor="w")
        self.v_popup = tk.BooleanVar(value=self.s.get("overlay_mode") == "popup")
        self._check(r, "처음부터 팝업 창으로 보기", self.v_popup).pack(anchor="w")

        r = self._row(t, "디자인", "버튼·입력 칸·스위치 모양을 하나로 맞춰요. 고르면 이 창이 바로 바뀌어요. "
                      "노치 모양은 목소리에 반응하는 빛이에요. 빛 구슬·원형 파형·선 물결 중 하나를 골라요. 듣기는 파랑, 생각은 초록, 대답은 금빛이고 깜빡이지 않고 움직임으로만 보여요. "
                      "저장하면 바로 적용돼요. 노치 색은 '단순하게' 모양에서만 써요.")
        g = ttk.Frame(r)
        g.pack(fill="x")
        ttk.Label(g, text="버튼 모양").grid(row=0, column=0, sticky="w", padx=(0, self.px(14)), pady=self.px(4))
        self.v_shape = tk.StringVar(value=UI.shape())
        UI.Segmented(g, UI.SHAPES, self.v_shape, self.px, COLORS, font=_font(10),
                     on_change=UI.set_shape).grid(row=0, column=1, sticky="w", pady=self.px(4))
        import notch_fx
        ttk.Label(g, text="노치 모양").grid(row=1, column=0, sticky="w", padx=(0, self.px(14)), pady=self.px(4))
        cur_look = self.s.get("notch_look", "strands")
        self.v_look = tk.StringVar(value=cur_look if cur_look in dict(notch_fx.LOOKS) else "strands")
        names = {k: lab.split(" · ")[0] for k, lab in notch_fx.LOOKS}
        # 한 줄에 다 넣으면 창 밖으로 넘쳐서 세 줄: 빛 구슬 | 원형 파형 | 선 물결 (같은 값을 나눠 씀)
        groups = [
            ("노치 모양", [k for k, _l in notch_fx.LOOKS if not notch_fx.is_wave(k) and k not in notch_fx.CIRCLES]),
            ("원형 파형", list(notch_fx.CIRCLES)),
            ("선 물결", [k for k, _l in notch_fx.LOOKS if notch_fx.is_wave(k)]),
        ]
        for gi, (title, keys) in enumerate(groups, 1):
            if gi > 1:
                ttk.Label(g, text=title).grid(row=gi, column=0, sticky="w", padx=(0, self.px(14)), pady=self.px(4))
            UI.Segmented(g, [(k, names[k]) for k in keys], self.v_look, self.px, COLORS, font=_font(10),
                         on_change=lambda _v: self._notch_preview_draw()).grid(row=gi, column=1, sticky="w",
                                                                                pady=self.px(4))
        ttk.Label(g, text="노치 색").grid(row=4, column=0, sticky="w", padx=(0, self.px(14)), pady=self.px(4))
        import render as R
        cur = self.s.get("notch_style", "calm")
        self.v_notch = tk.StringVar(value=cur if cur in dict(R.STYLE_NAMES) else "calm")
        short = [("calm", "차분하게"), ("coral", "코랄 그대로"), ("color", "상태별 색")]
        UI.Segmented(g, short, self.v_notch, self.px, COLORS, font=_font(10),
                     on_change=lambda _v: self._notch_preview_draw()).grid(row=4, column=1, sticky="w",
                                                                            pady=self.px(4))
        ttk.Label(g, text="노치 크기").grid(row=5, column=0, sticky="w", padx=(0, self.px(14)), pady=self.px(4))
        sz = ttk.Frame(g)
        sz.grid(row=5, column=1, sticky="w", pady=self.px(4))
        try:
            cur_size = float(self.s.get("notch_size", R.SIZE_DEFAULT))
        except (TypeError, ValueError):
            cur_size = 1.0
        self.v_size = tk.DoubleVar(value=max(R.SIZE_MIN, min(R.SIZE_MAX, cur_size)))
        self._size_loaded = round(self.v_size.get(), 2)
        ttk.Label(sz, text="작게", style="Sub.TLabel").pack(side="left")
        Slider(sz, R.SIZE_MIN, R.SIZE_MAX, self.v_size, self.px(220), self.px).pack(side="left", padx=8)
        ttk.Label(sz, text="크게", style="Sub.TLabel").pack(side="left")
        self.l_size = ttk.Label(sz, text="", style="Sub.TLabel")
        self.l_size.pack(side="left", padx=(self.px(10), 0))
        self.v_size.trace_add("write", lambda *_a: self._size_changed())
        self.l_notch = ttk.Label(r, text="", style="Sub.TLabel")
        self.l_notch.pack(anchor="w", pady=(self.px(6), 0))
        # 노치 3칸이 딱 들어가는 폭으로 고정 (아하·Gemini: 오른쪽 빈 칸 없애고 같은 폭 3칸)
        import render as _R
        # 미리보기는 카드 폭에 맞춰 1.1배까지만 실제로 커지고, 그 위는 같은 폭 안에서 비율만 보여 줌
        cell = int(max(_R.NOTCH_W, _R.FX_W * PREVIEW_GROW) * 0.8 * self._scale) + self.px(24)
        self._notch_cv = tk.Canvas(r, height=self.px(44 + 44 * 0.8 * PREVIEW_GROW), width=cell * 3, bg=BG,
                                   highlightthickness=0, bd=0)
        self._notch_cv.pack(anchor="w", pady=(self.px(8), 0))
        self._notch_imgs = []
        self._notch_t0 = 0.0
        self._size_changed()

        r = self._row(t, "윈도우 켤 때 자동 실행")
        self.v_auto = tk.BooleanVar(value=self._autostart_state())
        self._check(r, "컴퓨터 켜면 뒤에서 조용히 시작하기", self.v_auto).pack(anchor="w")
        self.v_autoupd = tk.BooleanVar(value=bool(self.s.get("auto_update", True)))
        self._check(r, "새 버전이 나오면 비서가 쉴 때 알아서 바꾸기", self.v_autoupd).pack(anchor="w")

        r = self._row(t, "화면 직접 조작", "명령으로 안 되는 일은 화면을 보면서 마우스·키보드로 직접 해요. "
                      "결제·비밀번호·약관 동의는 언제나 지훈님이 직접 해요. 보내기·삭제는 말로 여쭤본 뒤에 해요.")
        self.v_control = tk.BooleanVar(value=bool(self.s.get("computer_control", True)))
        self._check(r, "화면 보고 직접 조작하기", self.v_control).pack(anchor="w")
        self.v_remember = tk.BooleanVar(value=bool(self.s.get("remember_actions", True)))
        self._check(r, "한 번 해 본 순서는 기억했다가 바로 다시 하기", self.v_remember).pack(anchor="w")
        self.v_booking = tk.BooleanVar(value=bool(self.s.get("allow_booking", False)))
        self._check(r, "예약 허용 (예약 확정 직전에 한 번 더 말로 여쭤봐요)", self.v_booking).pack(anchor="w")

        r = self._row(t, "화면 보고 답하기·최근 기록",
                      "\"이거 뭐야\", \"번역해 줘\" 하면 앞에 있는 창만 찍어서 대답 AI 에 보여 줘요. 사진은 저장하지 않고, "
                      "은행·결제·비밀번호 창은 보내지 않아요. 최근 기록은 비서가 튼 영상·검색·연 프로그램과 10분 안에 나눈 말만 "
                      "이 PC 에 남겨요. \"기록 지워\" 하면 지워요. \"기억해 둬\" 한 메모는 대답할 때 참고하도록 대답 AI 에 같이 보내요 "
                      "(비밀번호·계좌 같은 번호는 빼요).")
        self.v_screen_ask = tk.BooleanVar(value=bool(self.s.get("screen_ask", True)))
        self._check(r, "\"이거 뭐야\" 하면 화면 보고 답하기", self.v_screen_ask).pack(anchor="w")
        self.v_history = tk.BooleanVar(value=bool(self.s.get("remember_history", True)))
        self._check(r, "최근에 한 일 기억하기 (\"아까 보던 영상 다시\")", self.v_history).pack(anchor="w")
        self.v_memo_ai = tk.BooleanVar(value=bool(self.s.get("memo_to_ai", True)))
        self._check(r, "\"기억해 둬\" 한 것을 대답할 때 참고하기", self.v_memo_ai).pack(anchor="w")

        r = self._row(t, "알림 읽어 주기·게임 중 방해 금지",
                      "카톡 알림이 오면 노치에 띄우고 읽어 드려요(다른 앱은 아래에서 더할 수 있어요). 카톡 창이나 채팅방은 절대 열지 않아서 "
                      "읽음 표시(1)가 그대로 남아요. 알림을 소리로 바꿀 때만 고른 목소리 서버를 써요 (목소리 탭에서 PC 안으로 바꿀 수 있어요). "
                      "게임 중에는 알림·노치를 멈췄다가 끝나면 몇 개 왔는지만 알려 드려요.")
        self.v_notify = tk.BooleanVar(value=bool(self.s.get("notify_enabled", True)))
        self._check(r, "알림 오면 읽어 주기", self.v_notify).pack(anchor="w")
        self.v_notify_speak = tk.BooleanVar(value=bool(self.s.get("notify_speak", True)))
        self._check(r, "소리 내서 읽기 (끄면 노치에만 띄움)", self.v_notify_speak).pack(anchor="w")
        ttk.Label(r, text="읽을 앱 (기본: 카카오톡만. 쉼표로 더하기, 예: 카카오톡, 디스코드. 비우면 전부)").pack(anchor="w", pady=(6, 0))
        self.v_notify_apps = tk.StringVar(value=str(self.s.get("notify_apps", "")))
        self._entry(r, textvariable=self.v_notify_apps).pack(fill="x")
        self.v_game_quiet = tk.BooleanVar(value=bool(self.s.get("game_quiet", True)))
        self._check(r, "게임 중에는 방해하지 않기", self.v_game_quiet).pack(anchor="w", pady=(6, 0))

    def _size_value(self) -> float:
        import render as R
        try:
            return round(max(R.SIZE_MIN, min(R.SIZE_MAX, float(self.v_size.get()))), 2)
        except (tk.TclError, ValueError, AttributeError):
            return 1.0

    def _size_changed(self):
        k = self._size_value()
        self.l_size.configure(text=f"{k:.2f}배" + ("  (기본)" if abs(k - R.SIZE_DEFAULT) < 0.01 else ""))
        self._notch_preview_draw()

    def _notch_preview_draw(self):
        """노치 미리보기 (듣는 중·생각 중·대답하는 중). 이 페이지가 보일 때만 15fps 로 움직임."""
        import math
        import time
        import render as R
        from PIL import Image, ImageTk
        cv = getattr(self, "_notch_cv", None)
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
        except tk.TclError:
            return
        import notch_fx
        style = self.v_notch.get()
        look = self.v_look.get() if hasattr(self, "v_look") else "strands"
        if look == "simple":
            self.l_notch.configure(text=dict(R.STYLE_NAMES).get(style, ""))
        else:
            self.l_notch.configure(text=dict(notch_fx.LOOKS).get(look, ""))
        if not self._notch_t0:
            self._notch_t0 = time.time()
        t = time.time() - self._notch_t0
        k = self._size_value()
        sc = 0.8 * self._scale * min(k, PREVIEW_GROW) / k
        talk = max(0.0, math.sin(t * 2.1)) * (0.55 + 0.45 * math.sin(t * 9.0) ** 2)
        views = [("듣는 중", R.View(state="listening", level=talk)), ("생각 중", R.View(state="thinking")),
                 ("대답하는 중", R.View(state="speaking", level=0.35 + 0.35 * abs(math.sin(t * 6.3))))]
        w = int(cv.cget("width"))
        cell = w / 3
        cv.delete("all")
        self._notch_imgs = []
        UI.round_box(cv, 0, 0, w, int(cv.cget("height")), UI.radius(0, "card", self.px) // 2, "#080809",
                     _bg_of(cv.master), BORDER)
        for i, (name, v) in enumerate(views):
            v.style, v.scale, v.t, v.look = style, sc, t, look
            v.size = self._size_value()
            v.w, v.h = R.notch_target(v)
            im = R.render_notch(v)
            bg = Image.new("RGBA", im.size, (8, 8, 9, 255))
            bg.alpha_composite(im)
            ph = ImageTk.PhotoImage(bg.convert("RGB"))
            self._notch_imgs.append(ph)
            cx = int(cell * i + cell / 2)
            cv.create_image(cx, self.px(12), image=ph, anchor="n")
            cv.create_text(cx, int(cv.cget("height")) - self.px(10), text=name, fill=SUB, font=_font(9))
        try:
            visible = cv.winfo_ismapped()
        except tk.TclError:
            visible = False
        job = getattr(self, "_notch_job", None)
        if job:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass
        self._notch_job = self.root.after(66 if visible else 400, self._notch_preview_draw)

    # ---------- 대답 AI ----------
    def _tab_ai(self, nb):
        import fallback_ai as fb
        t = self._page(nb, "대답 AI")

        r = self._row(t, "대답 순서",
                      "명령이 아닌 질문에 대답할 AI 순서예요. 앞의 AI 가 막히면(잔액 부족, 로그인 안 됨, 한도, 오류) "
                      "말하기 전에 바로 다음으로 넘어가요. 노치에 어느 AI 가 대답했는지 작게 보여요.")
        cur = [fb.ALIASES.get(x, x) for x in (self.s.get("ai_order") or fb.DEFAULT_ORDER)]
        idx = next((i for i, o in enumerate(ORDERS) if o[0][:3] == cur[:3]), 0)
        self.cb_order = self._combo(r, [(i, o[1]) for i, o in enumerate(ORDERS)], idx, width=52)
        self.cb_order.pack(anchor="w")

        r = self._row(t, "Gemini 키 (무료)",
                      "구글 AI Studio 에서 무료로 만들 수 있어요. 버튼을 누르고 구글 계정으로 들어가서 'API 키 만들기' 후 "
                      "복사해서 여기 붙여 넣으세요. 무료 사용분의 대화는 구글이 서비스 개선에 쓸 수 있어요.")
        row = ttk.Frame(r)
        row.pack(fill="x")
        self._gem_old = fb.api_key("GEMINI_API_KEY")
        self.e_gem = self._entry(row, self._gem_old, show="•", width=34)
        self.e_gem.pack(side="left")
        self._btn(row, "보기", lambda: self.e_gem.configure(show="" if self.e_gem.cget("show") else "•")).pack(side="left", padx=6)
        self._btn(row, "무료 키 만들러 가기", lambda: webbrowser.open(GEMINI_KEY_URL)).pack(side="left")
        row2 = ttk.Frame(r)
        row2.pack(fill="x", pady=(6, 0))
        self._btn(row2, "연결 확인", self._test_gemini).pack(side="left")
        self.l_gem = ttk.Label(row2, text="", style="Sub.TLabel")
        self.l_gem.pack(side="left", padx=8)

        r = self._row(t, "Claude Pro (구독으로 대답)",
                      "이 PC 의 Claude Code 가 Pro 계정으로 로그인돼 있으면 그걸로 대답해요. API 요금은 안 나가지만 "
                      "대답마다 몇 초 더 걸리고 Pro 사용 한도를 같이 써요.")
        self.v_pro = tk.BooleanVar(value=bool(self.s.get("claude_pro_enabled", True)))
        self._check(r, "Claude Pro 로 대답하기", self.v_pro).pack(anchor="w")
        self.cb_pro_model = self._combo(r, PRO_MODELS, self.s.get("claude_pro_model", "haiku"))
        self.cb_pro_model.pack(anchor="w", pady=(4, 0))
        self.v_pro_web = tk.BooleanVar(value=bool(self.s.get("claude_pro_web_search", True)))
        self._check(r, "필요하면 인터넷 검색해서 답하기 (조금 더 느려짐)", self.v_pro_web).pack(anchor="w", pady=(4, 0))
        self._pro_path = self.s.get("claude_pro_path", "") or ""
        found = fb.claude_code_path(self.s)
        row = ttk.Frame(r)
        row.pack(fill="x", pady=(6, 0))
        self._btn(row, "연결 확인", self._test_pro).pack(side="left")
        self._btn(row, "Claude Code 직접 찾기", self._browse_pro).pack(side="left", padx=6)
        self.l_pro = ttk.Label(r, text=("Claude Code 찾음: " + found) if found else
                               "이 PC 에서 Claude Code 를 찾지 못했어요. 'Claude Code 직접 찾기'로 claude.exe 를 골라 주세요.",
                               style="Sub.TLabel", wraplength=540, justify="left")
        self.l_pro.pack(anchor="w", pady=(4, 0))

    def _ai_settings(self) -> dict:
        s = dict(self.s)
        s["claude_pro_model"] = self._combo_value(self.cb_pro_model, PRO_MODELS)
        s["claude_pro_web_search"] = bool(self.v_pro_web.get())
        s["claude_pro_path"] = self._pro_path
        s["claude_pro_enabled"] = True
        return s

    def _run_test(self, name: str, label, key=None):
        import fallback_ai as fb
        label.configure(text="확인하는 중…")
        settings = self._ai_settings()

        def run():
            ok, msg = fb.test_route(name, settings, key=key)
            text = ("연결됐어요: " + msg) if ok else ("안 됐어요: " + msg)
            self.root.after(0, lambda: label.configure(text=text))
        threading.Thread(target=run, daemon=True).start()

    def _test_gemini(self):
        key = self.e_gem.get().strip()
        if not key:
            self.l_gem.configure(text="키를 먼저 붙여 넣어 주세요.")
            return
        self._run_test("gemini", self.l_gem, key=key)

    def _test_pro(self):
        self._run_test("claude_pro", self.l_pro)

    def _browse_pro(self):
        p = filedialog.askopenfilename(parent=self.root, title="claude.exe 고르기",
                                       filetypes=[("Claude Code", "claude.exe claude.cmd claude"), ("모든 파일", "*.*")])
        if p:
            self._pro_path = p
            self.l_pro.configure(text="Claude Code: " + p)

    # ---------- 업데이트 ----------
    def _update_click(self):
        import updater
        self.l_upd.configure(text="새 버전 확인하는 중…")

        def run():
            kind, info = updater.check_now()
            self.root.after(0, lambda: self._update_result(kind, info))
        threading.Thread(target=run, daemon=True).start()

    def _update_result(self, kind: str, info: str):
        import updater
        if kind == "none":
            self.l_upd.configure(text="업데이트 받을 곳이 아직 연결되지 않았어요")
            return
        if kind == "error":
            self.l_upd.configure(text="확인하지 못했어요. 인터넷 연결을 봐 주세요")
            return
        if kind == "latest":
            self.l_upd.configure(text=f"이미 최신 버전이에요 ({info})")
            return
        self.l_upd.configure(text=f"새 버전 {info} 받아 둠")
        extra = ""
        if updater.blocked_version() == info:
            extra = ("\n\n지난번엔 다른 프로그램이 비서 폴더를 쓰고 있어서 바꾸지 못했어요. "
                     "그래도 안 되면 PC 를 다시 시작해 주세요. 켜질 때 먼저 바꿔요.")
        if not messagebox.askyesno("클로드 음성비서",
                                   f"새 버전 {info} 을 받아 뒀어요. 지금 바꿀까요?\n"
                                   "비서가 몇 초 꺼졌다가 새 버전으로 다시 켜져요. 이 창은 닫혀요." + extra):
            self.l_upd.configure(text=f"새 버전 {info} 은 비서가 쉴 때 알아서 바뀌어요")
            return
        updater.apply_staged_now()
        self.root.destroy()   # 이 창이 프로그램 폴더를 잡고 있으면 바꿔 끼울 수 없어서 바로 닫음

    def _toggle_key(self):
        self.e_key.configure(show="" if self.e_key.cget("show") else "•")

    @staticmethod
    def _autostart_state() -> bool:
        try:
            import install_tools
            return install_tools.autostart_enabled()
        except Exception:
            return True

    # ---------- 목소리·마이크 ----------
    def _tab_voice(self, nb):
        t = self._page(nb, "목소리·마이크")

        r = self._row(t, "마이크")
        try:
            from audio import list_input_devices
            devs = list_input_devices()
        except Exception:
            devs = []
        self.mic_pairs = [(None, "윈도우 기본 마이크")] + [(i, n) for i, n in devs]
        self.cb_mic = self._combo(r, self.mic_pairs, self.s.get("mic_device"))
        self.cb_mic.configure(width=50)
        self.cb_mic.pack(anchor="w")

        r = self._row(t, "듣기 자동 맞춤", "마이크 민감도, 말 끝을 기다리는 시간, 호출어 기준을 쓰면서 알아서 맞춰요. "
                      "방이 시끄러운지, 얼마나 크게·빠르게 말하는지, 말이 중간에 잘렸는지를 보고 조금씩 고쳐요. "
                      "숫자만 이 PC에 남기고 소리·글은 남기지 않아요. 끄면 아래에서 직접 정할 수 있어요.")
        self.v_auto_tune = tk.BooleanVar(value=bool(self.s.get("auto_tune", True)))
        self._check(r, "알아서 맞추기 (권장)", self.v_auto_tune).pack(anchor="w")
        self.adv_listen = ttk.Frame(t)
        self.adv_listen.pack(fill="x")
        t_main, t = t, self.adv_listen
        r = self._row(t, "마이크 민감도", "높이면 마이크에서 멀리 떨어져 작게 말해도 알아서 소리를 키워서 들어요. "
                      "주변 소리에 자꾸 반응하면 조금 낮춰 주세요.")
        self.v_micsens = tk.DoubleVar(value=float(self.s.get("mic_sensitivity", 0.6)))
        row = ttk.Frame(r)
        row.pack(fill="x")
        ttk.Label(row, text="가까이만", style="Sub.TLabel").pack(side="left")
        Slider(row, 0.0, 1.0, self.v_micsens, self.px(300), self.px).pack(side="left", padx=8)
        ttk.Label(row, text="멀리서도", style="Sub.TLabel").pack(side="left")

        r = self._row(t, "호출어 민감도", "높이면 잘못 깨어나는 일이 줄고, 낮추면 작게 불러도 잘 깨어나요.")
        self.v_sens = tk.DoubleVar(value=float(self.s.get("wake_sensitivity", 0.75)))
        row = ttk.Frame(r)
        row.pack(fill="x")
        ttk.Label(row, text="잘 깨어남", style="Sub.TLabel").pack(side="left")
        Slider(row, 0.55, 0.95, self.v_sens, self.px(300), self.px).pack(side="left", padx=8)
        ttk.Label(row, text="신중하게", style="Sub.TLabel").pack(side="left")

        r = self._row(t, "말 끝 알아채는 속도", "짧을수록 빨리 대답해요. 말하다 중간에 끊기면 조금 늘려 주세요.")
        self.v_endsil = tk.DoubleVar(value=float(self.s.get("end_silence_sec", 0.8)))
        row = ttk.Frame(r)
        row.pack(fill="x")
        ttk.Label(row, text="빠르게", style="Sub.TLabel").pack(side="left")
        Slider(row, 0.3, 2.0, self.v_endsil, self.px(300), self.px).pack(side="left", padx=8)
        ttk.Label(row, text="여유 있게", style="Sub.TLabel").pack(side="left")

        t = t_main
        r = self._row(t, "대화 끝내는 시간", "아무 말 없이 이 시간이 지나면 대화를 끝내고 다시 기다려요.")
        self._after_adv = t.pack_slaves()[-1]

        def _show_adv(*_):
            if self.v_auto_tune.get():
                self.adv_listen.pack_forget()
            else:
                self.adv_listen.pack(fill="x", before=self._after_adv)
        self.v_auto_tune.trace_add("write", _show_adv)
        _show_adv()
        self.v_timeout = tk.IntVar(value=int(self.s.get("conversation_timeout_sec", 25)))
        row = ttk.Frame(r)
        row.pack(fill="x")
        self._boxed(row, lambda box: ttk.Spinbox(box, from_=10, to=90, increment=5, textvariable=self.v_timeout,
                                                  width=6, style="Field.TSpinbox")).pack(side="left")
        ttk.Label(row, text=" 초").pack(side="left")

        r = self._row(t, "음성 인식 방식")
        cur = "vosk" if self.s.get("stt_engine") == "vosk" else f"whisper:{self.s.get('whisper_model', 'small')}"
        self.cb_stt = self._combo(r, STT, cur)
        self.cb_stt.pack(anchor="w")

        r = self._row(t, "목소리 크기", "윈도우 전체 볼륨과 따로 비서 목소리만 조절해요.")
        self.v_vol = tk.DoubleVar(value=float(self.s.get("tts_volume", 0.6)))
        row = ttk.Frame(r)
        row.pack(fill="x")
        ttk.Label(row, text="작게", style="Sub.TLabel").pack(side="left")
        Slider(row, 0.1, 1.0, self.v_vol, self.px(300), self.px).pack(side="left", padx=8)
        ttk.Label(row, text="크게", style="Sub.TLabel").pack(side="left")

        r = self._row(t, "목소리",
                      "말투를 고르면 목소리·빠르기·높낮이가 한 번에 바뀌어요. 하나씩 따로 바꿔도 돼요. "
                      "슈퍼토닉 목소리는 PC 안에서 만들어서 인터넷 없이도 되고 대답이 빨리 시작돼요(높낮이 조절은 없어요). "
                      "알림은 남이 보낸 글이라 늘 PC 안에서 만든 목소리로 읽어요.")
        self.voice_pairs = list(voice_list.all_voices())
        cur_voice = self.s.get("tts_voice", "ko-KR-SunHiNeural")
        if cur_voice not in [p[0] for p in self.voice_pairs]:
            self.voice_pairs.insert(0, (cur_voice, cur_voice))
        self.preset_pairs = [(None, "직접 고르기")] + [(i, p[0]) for i, p in enumerate(voice_list.PRESETS)]
        grid = ttk.Frame(r)
        grid.pack(fill="x")
        ttk.Label(grid, text="말투").grid(row=0, column=0, sticky="w", pady=self.px(3))
        self.cb_preset = self._combo(grid, self.preset_pairs, None)
        self.cb_preset.grid(row=0, column=1, sticky="w", padx=(self.px(12), 0), pady=self.px(3))
        self.cb_preset.bind("<<ComboboxSelected>>", lambda _e: self._apply_preset())
        ttk.Label(grid, text="목소리").grid(row=1, column=0, sticky="w", pady=self.px(3))
        self.cb_voice = self._combo(grid, self.voice_pairs, cur_voice)
        self.cb_voice.configure(width=50)
        self.cb_voice.grid(row=1, column=1, sticky="w", padx=(self.px(12), 0), pady=self.px(3))
        self.v_rate = tk.DoubleVar(value=voice_list.parse_rate(self.s.get("tts_rate", "+10%")))
        self.v_pitch = tk.DoubleVar(value=voice_list.parse_pitch(self.s.get("tts_pitch", "+0Hz")))
        for i, (name, var, rng, unit) in enumerate((("빠르기", self.v_rate, voice_list.RATE_RANGE, "%"),
                                                     ("높낮이", self.v_pitch, voice_list.PITCH_RANGE, "Hz")), 2):
            ttk.Label(grid, text=name).grid(row=i, column=0, sticky="w", pady=self.px(3))
            cell = ttk.Frame(grid)
            cell.grid(row=i, column=1, sticky="w", padx=(self.px(12), 0), pady=self.px(3))
            Slider(cell, rng[0], rng[1], var, self.px(260), self.px).pack(side="left")
            lab = ttk.Label(cell, style="Sub.TLabel", width=7)
            lab.pack(side="left", padx=(self.px(8), 0))

            def show(*_a, v=var, lb=lab, u=unit):
                lb.configure(text=f"{int(round(v.get())):+d}{u}")
            var.trace_add("write", show)
            show()
        row = ttk.Frame(r)
        row.pack(fill="x", pady=(self.px(8), 0))
        self._btn(row, "들어보기", self._preview_voice, primary=True).pack(side="left")
        self._btn(row, "기본으로", self._reset_voice).pack(side="left", padx=self.px(8))
        try:
            import supertonic_tts
            st = supertonic_tts.status_text(self.s)
        except Exception:  # noqa: BLE001
            st = ""
        used = voice_status_text(self.s.get("tts_voice", ""))
        if used:
            st = (used + "\n" + st) if st else used
        if st:
            lab = ttk.Label(r, text=st, style="Sub.TLabel", justify="left")
            lab.pack(anchor="w", fill="x", pady=(self.px(6), 0))
            r.bind("<Configure>", lambda e, lb=lab: lb.configure(wraplength=max(200, e.width - 4)), add="+")
        threading.Thread(target=self._refresh_voices, daemon=True).start()

        r = self._row(t, "알림 읽는 목소리",
                      "카톡 같은 알림도 고른 목소리 그대로 읽어요. 이때 알림 글이 마이크로소프트 목소리 서버로 가요. "
                      "끄면 알림 글은 PC 밖으로 안 나가고, 아래 PC 안 목소리로 읽어요 (목소리가 조금 달라요). "
                      "인터넷이 안 될 때도 아래 목소리로 읽어요.")
        self.v_notify_online = tk.BooleanVar(value=str(self.s.get("notify_mode", "chosen")) != "pc")
        self._check(r, "알림도 고른 목소리로 읽기 (알림 글이 인터넷으로 나가요)",
                    self.v_notify_online).pack(anchor="w")
        ttk.Label(r, text="PC 안에서 읽을 때 목소리").pack(anchor="w", pady=(self.px(10), self.px(4)))
        self.cb_notify_voice = self._combo(r, NOTIFY_VOICE, self.s.get("notify_voice", "auto"))
        self.cb_notify_voice.pack(anchor="w")

        r = self._row(t, "대답 도중 멈추기",
                      "말하는 도중에 \"클로드\" 하면 멈추고 바로 들어요. \"클로드, 그만\" 하면 멈추고 대화를 끝내요. "
                      "노치를 눌러도 멈춰요. 스피커에서 나오는 제 목소리를 지훈님 말로 착각하지 않게, 또렷하고 큰 목소리만 받아요.")
        self.v_barge = tk.BooleanVar(value=bool(self.s.get("barge_in", True)))
        self._check(r, "말로 끊기 (\"클로드\" / \"클로드, 그만\")", self.v_barge).pack(anchor="w")
        ttk.Label(r, text="\"그만\"만 말해도 멈추기").pack(anchor="w", pady=(self.px(8), self.px(4)))
        self.cb_stopword = self._combo(r, STOP_WORD, self.s.get("barge_stop_word", "auto"))
        self.cb_stopword.pack(anchor="w")
        self.v_aec = tk.BooleanVar(value=self.s.get("echo_cancel", True) is not False)
        self._check(r, "스피커 소리 지우기 (메아리 제거)", self.v_aec).pack(anchor="w", pady=(self.px(10), 0))
        try:
            import aec
            st = aec.status_text(self.s)
        except Exception:  # noqa: BLE001
            st = ""
        if st:
            lab = ttk.Label(r, text=st, style="Sub.TLabel", justify="left")
            lab.pack(anchor="w", fill="x", pady=(self.px(4), 0))
            r.bind("<Configure>", lambda e, lb=lab: lb.configure(wraplength=max(200, e.width - 4)), add="+")

    def _voice_choice(self):
        return (self._combo_value(self.cb_voice, self.voice_pairs),
                voice_list.rate_str(self.v_rate.get()), voice_list.pitch_str(self.v_pitch.get()))

    def _apply_preset(self):
        i = self._combo_value(self.cb_preset, self.preset_pairs)
        if i is None:
            return
        _name, voice, rate, pitch = voice_list.PRESETS[i]
        idx = next((k for k, p in enumerate(self.voice_pairs) if p[0] == voice), None)
        if idx is not None:
            self.cb_voice.current(idx)
        self.v_rate.set(rate)
        self.v_pitch.set(pitch)
        self._preview_voice()

    def _reset_voice(self):
        self.cb_preset.current(1)
        self._apply_preset()

    def _refresh_voices(self):
        """마이크로소프트에서 실제로 쓸 수 있는 목소리 목록을 받아 와 고침 (안 되면 기본 목록 그대로)."""
        if voice_list.refresh() is None:
            return
        pairs = voice_list.all_voices()

        def apply():
            try:
                cur = self._combo_value(self.cb_voice, self.voice_pairs)
                new = list(pairs)
                if cur not in [p[0] for p in new]:
                    new.insert(0, (cur, cur))
                self.voice_pairs = new
                self.cb_voice.configure(values=[p[1] for p in new])
                self.cb_voice.current(next(k for k, p in enumerate(new) if p[0] == cur))
            except Exception:  # noqa: BLE001
                pass
        try:
            self.root.after(0, apply)
        except Exception:  # noqa: BLE001
            pass

    def _preview_voice(self):
        voice, rate, pitch = self._voice_choice()
        name = self.e_name.get().strip()
        line = f"네, {name}님. 이 목소리로 대답할게요." if name else "네. 이 목소리로 대답할게요."

        def run():
            try:
                from tts import Speaker
                prev = getattr(self, "_preview_speaker", None)
                if prev:
                    prev.stop()
                sp = Speaker(voice, rate, float(self.v_vol.get()), pitch)
                self._preview_speaker = sp
                sp.say(line)
            except Exception as e:  # noqa: BLE001
                self.root.after(0, lambda err=str(e): messagebox.showerror("목소리", f"재생하지 못했어요.\n{err}"))
        threading.Thread(target=run, daemon=True).start()

    # ---------- 받아쓰기 정확도 ----------
    def _tab_stt(self, nb):
        import fallback_ai as fb
        t = self._page(nb, "받아쓰기")

        r = self._row(t, "Deepgram 받아쓰기 (인터넷, 더 정확)",
                      "Deepgram 에 가입해서 만든 키를 붙여 넣으면, 말을 Deepgram 으로 받아써요. 설치된 앱·게임 이름과 "
                      "고쳐 말해서 배운 말을 같이 알려 줘서 이름을 더 잘 알아들어요. 인터넷이 끊기거나, 키가 틀리거나, "
                      "크레딧이 떨어지면 '목소리·마이크' 탭의 PC 받아쓰기로 알아서 바꿔요.")
        self.v_dg = tk.BooleanVar(value=bool(self.s.get("deepgram", True)))
        self._check(r, "키가 있으면 Deepgram 으로 받아쓰기", self.v_dg).pack(anchor="w")
        row = ttk.Frame(r)
        row.pack(fill="x", pady=(4, 0))
        self._dg_old = fb.api_key("DEEPGRAM_API_KEY")
        self.e_dg = self._entry(row, self._dg_old, show="•", width=34)
        self.e_dg.pack(side="left")
        self._btn(row, "보기", lambda: self.e_dg.configure(show="" if self.e_dg.cget("show") else "•")).pack(side="left", padx=6)
        self._btn(row, "키 만들러 가기", lambda: webbrowser.open(DEEPGRAM_KEY_URL)).pack(side="left")
        row2 = ttk.Frame(r)
        row2.pack(fill="x", pady=(6, 0))
        self._btn(row2, "연결 확인", self._test_deepgram).pack(side="left")
        self.l_dg = ttk.Label(row2, text="", style="Sub.TLabel", wraplength=420, justify="left")
        self.l_dg.pack(side="left", padx=8)

        r = self._row(t, "목소리 맞춤 학습 (이 PC 안에만 저장)",
                      "잘못 알아들었을 때 '아니, 유희왕 마스터 듀얼'처럼 고쳐 말하면, 틀린 말과 맞는 말을 기억했다가 "
                      "다음부터 알아서 고쳐요. 녹음 모으기를 켜면 잘못 알아들은 녹음과 맞는 문장을 모아 두었다가, "
                      "나중에 받아쓰기를 목소리에 맞게 학습시키는 데 써요. 인터넷으로 보내지 않아요.")
        self.v_vlearn = tk.BooleanVar(value=bool(self.s.get("voice_learn", True)))
        self._check(r, "고쳐 말한 말 기억하기", self.v_vlearn).pack(anchor="w")
        self.v_vsamples = tk.BooleanVar(value=self.s.get("voice_samples") is True)
        self._check(r, "잘못 알아들은 녹음을 이 PC 안에 모으기", self.v_vsamples).pack(anchor="w")
        self.l_vl = ttk.Label(r, text="", style="Sub.TLabel")
        self.l_vl.pack(anchor="w", pady=(4, 0))
        self._btn(r, "고친 말·녹음 모두 지우기", self._forget_voice).pack(anchor="w", pady=(4, 0))
        self._voice_stats()

        r = self._row(t, "잘못 들은 말 (이 PC 안에만 저장)",
                      "비서가 들은 말을 최근 150개까지 적어 둬요. 잘못 알아들었으면 '방금 잘못 들었어'라고 말해 주세요. "
                      "'윤가놈 기억해'처럼 이름을 가르치면 소리가 비슷하게 들려도 그 이름으로 알아들어요. "
                      "'복사'를 누르면 기록을 붙여 넣을 수 있게 복사해요. 저절로 어디로도 보내지 않아요.")
        self.v_heard = tk.BooleanVar(value=bool(self.s.get("heard_log", True)))
        self._check(r, "들은 말 적어 두기", self.v_heard).pack(anchor="w")
        self.l_heard = ttk.Label(r, text="", style="Sub.TLabel", wraplength=self.px(520))
        self.l_heard.pack(anchor="w", pady=(4, 0))
        hrow = ttk.Frame(r)
        hrow.pack(anchor="w", pady=(4, 0))
        self._btn(hrow, "복사", self._heard_copy).pack(side="left")
        self._btn(hrow, "기록 지우기", self._heard_clear).pack(side="left", padx=self.px(8))
        self._heard_stats()

    # ---------- 어디서든 (클로드 서버) ----------
    def _tab_server(self, nb):
        import fallback_ai as fb
        t = self._page(nb, "어디서든")
        r = self._row(t, "휴대폰 비서 페이지의 부탁 받기 (구글 문서 'PC 명령함')",
                      "휴대폰의 클로드 비서 페이지(claude.ai)는 이 PC가 꺼져 있어도 대답해요. PC에 시킨 일은 지훈님 구글 문서 "
                      "'클로드 비서 PC 명령함'에 적히고, 이 PC는 3분마다 읽기만 해서 영상·소리·앱·창·알림·메모·전원 일만 해요.")
        self.v_inbox = tk.BooleanVar(value=bool(self.s.get("phone_inbox", True)))
        self._check(r, "켜기 (저장하고 비서를 다시 켜면 적용)", self.v_inbox).pack(anchor="w", pady=(4, 0))
        ttk.Label(r, text=self._inbox_state(), style="Sub.TLabel", wraplength=self.px(520)).pack(anchor="w", pady=(2, 0))
        r = self._row(t, "휴대폰에서 쓰기 (집 PC + Tailscale, 무료)",
                      "이 PC 안에서 서버를 켜고, Tailscale 로 지훈님 기기끼리만 열어요(인터넷 전체에는 안 열어요). "
                      "PC와 아이폰 모두 Tailscale 에 같은 계정으로 로그인한 뒤 눌러 주세요. 켜 두면 비서가 켜질 때 함께 켜져요.")
        row = ttk.Frame(r)
        row.pack(fill="x", pady=(4, 0))
        self.b_phone = ttk.Button(row, text="휴대폰에서 쓰기 켜기", command=self._phone_on)
        self.b_phone.pack(side="left")
        self._phone_install = False
        self.l_phone = ttk.Label(r, text="", style="Sub.TLabel", wraplength=self.px(520))
        self.l_phone.pack(anchor="w", pady=(4, 0))
        self.l_phonecode = ttk.Label(r, text="", style="Sub.TLabel")
        self.l_phonecode.pack(anchor="w", pady=(2, 0))
        r = self._row(t, "클로드 서버에 붙기",
                      "서버 주소와 연결 번호 6자리를 넣고 연결을 누르면, 휴대폰·웹에서 부탁한 PC 일(유튜브, 앱 켜기 등)을 "
                      "이 PC 가 받아서 해요. 그때 대답은 부탁한 기기로 가요. 연결하면 1분 안에 저절로 붙어요.")
        row = ttk.Frame(r)
        row.pack(fill="x", pady=(4, 0))
        ttk.Label(row, text="서버 주소", style="Sub.TLabel").pack(side="left")
        self.e_srv = self._entry(row, str(self.s.get("server_url", "")), width=34)
        self.e_srv.pack(side="left", padx=6)
        row = ttk.Frame(r)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="연결 번호", style="Sub.TLabel").pack(side="left")
        self.e_srvcode = self._entry(row, "", width=10)
        self.e_srvcode.pack(side="left", padx=6)
        self.b_srvjoin = ttk.Button(row, text="연결", command=self._join_server)
        self.b_srvjoin.pack(side="left")
        self.l_srvjoin = ttk.Label(r, text="", style="Sub.TLabel")
        self.l_srvjoin.pack(anchor="w", pady=(4, 0))
        row = ttk.Frame(r)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="(번호 대신) 접속 열쇠", style="Sub.TLabel").pack(side="left")
        self._srv_old = fb.api_key("CLAUDE_SERVER_TOKEN")
        self.e_srvtok = self._entry(row, self._srv_old, show="•", width=34)
        self.e_srvtok.pack(side="left", padx=6)
        r = self._row(t, "휴대폰 연결",
                      "번호 받기를 누르고, 휴대폰에서 서버 주소로 들어가 이 6자리를 넣으면 연결돼요. "
                      "5분 동안 한 번만 쓸 수 있어요. 남에게 보여 주지 마세요.")
        row = ttk.Frame(r)
        row.pack(fill="x", pady=(4, 0))
        self.b_pair = ttk.Button(row, text="번호 받기", command=self._pair_code)
        self.b_pair.pack(side="left")
        self.l_pair = ttk.Label(row, text="", style="Sub.TLabel")
        self.l_pair.pack(side="left", padx=10)
        self._pair_job = None
        r = self._row(t, "서버 처음 올리기 (Oracle 무료, 지금은 안 써도 돼요)",
                      "1) '준비 글 복사'를 누르고 Oracle 서버 만들기 화면의 cloud-init 칸에 붙여 넣어요. "
                      "2) 서버가 만들어지면 공인 IP 를 아래에 넣고 'Oracle 서버 연결'을 눌러요. "
                      "서버가 켜질 때까지(보통 10분) 기다렸다가 이 PC 를 붙이고 휴대폰 번호를 보여 줘요.")
        self._btn(r, "준비 글 복사", self._oracle_copy).pack(anchor="w", pady=(4, 0))
        row = ttk.Frame(r)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="공인 IP", style="Sub.TLabel").pack(side="left")
        self.e_oip = self._entry(row, "", width=18)
        self.e_oip.pack(side="left", padx=6)
        self.b_oconn = ttk.Button(row, text="Oracle 서버 연결", command=self._oracle_connect)
        self.b_oconn.pack(side="left")
        self.l_oracle = ttk.Label(r, text="", style="Sub.TLabel", wraplength=520)
        self.l_oracle.pack(anchor="w", pady=(4, 0))
        r = self._row(t, "휴대폰으로 PC 켜기 준비",
                      "꺼진 PC를 휴대폰으로 켜려면(원격 켜기) 랜카드 설정이 필요해요. 누르면 관리자 확인 창이 뜨고, "
                      "'예'를 누르시면 랜카드 깨우기를 켜고 빠른 시작을 꺼요. 바이오스와 공유기 설정은 창에 나오는 안내대로 해 주세요.")
        self._btn(r, "원격 켜기 준비", self._wol_setup).pack(anchor="w", pady=(4, 0))

    def _wol_setup(self):
        """installer\\wol_setup.ps1 을 관리자 권한으로 (윈도우가 '예/아니요'를 물음). 지훈님이 누른 때만."""
        from pathlib import Path
        ps1 = Path(__file__).resolve().parent.parent / "installer" / "wol_setup.ps1"
        if not ps1.exists() or sys.platform != "win32":
            messagebox.showinfo("원격 켜기 준비", "준비 파일을 찾지 못했어요. 업데이트 뒤에 다시 눌러 주세요.")
            return
        import ctypes
        args = f'-NoProfile -ExecutionPolicy Bypass -File "{ps1}"'
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", args, str(ps1.parent), 1)
        if rc <= 32:
            messagebox.showinfo("원격 켜기 준비", "관리자 확인에서 '아니요'를 누르셨거나 창을 열지 못했어요.")

    def _join_server(self):
        """서버 주소 + 6자리 번호로 연결 (열쇠는 .env 에만 저장, 화면에 안 보임)."""
        import threading
        import pair_pc
        url, code = self.e_srv.get().strip(), self.e_srvcode.get().strip()
        self.l_srvjoin.configure(text="연결하는 중…")
        self.b_srvjoin.state(["disabled"])

        def work():
            ok, msg = pair_pc.connect(url, code)

            def done():
                self.b_srvjoin.state(["!disabled"])
                self.l_srvjoin.configure(text=msg)
                if ok:
                    import server_link
                    self.e_srvcode.delete(0, "end")
                    self.e_srv.delete(0, "end")
                    self.e_srv.insert(0, server_link.http_url(url if "://" in url else "https://" + url))
            try:
                self.after(0, done)
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=work, daemon=True).start()

    def _oracle_copy(self):
        """Oracle cloud-init 글을 클립보드에 (한 번용 번호는 .env 에만, 글에는 해시만)."""
        import oracle_setup
        try:
            text = oracle_setup.make_script()
        except Exception as e:  # noqa: BLE001
            self.l_oracle.configure(text=f"준비 글을 못 만들었어요 ({type(e).__name__}). 업데이트 뒤에 다시 눌러 주세요.")
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        self.l_oracle.configure(text="복사했어요. Oracle 화면의 cloud-init 칸에 Ctrl+V 로 붙여 넣어 주세요. "
                                     "다시 누르면 새 번호로 바뀌니, 붙여 넣은 뒤에는 누르지 마세요.")

    def _oracle_connect(self):
        """공인 IP 로 Oracle 서버가 켜질 때까지 기다렸다가 연결하고, 휴대폰 번호를 받아 보여 줌."""
        import threading
        import oracle_setup
        ip = self.e_oip.get().strip()
        if not oracle_setup.site_url(ip):
            self.l_oracle.configure(text="공인 IP 를 다시 확인해 주세요 (예: 152.70.1.2).")
            return
        self.b_oconn.state(["disabled"])

        def say(msg):
            try:
                self.after(0, lambda: self.l_oracle.configure(text=msg))
            except Exception:  # noqa: BLE001
                pass

        def work():
            ok, msg = oracle_setup.connect(ip, progress=say)
            got = None
            url = oracle_setup.site_url(ip)
            if ok:
                import fallback_ai
                import server_link
                got = server_link.pair_code(url, fallback_ai.api_key("CLAUDE_SERVER_TOKEN"))

            def done():
                self.b_oconn.state(["!disabled"])
                if not ok:
                    self.l_oracle.configure(text=msg)
                    return
                self.e_srv.delete(0, "end")
                self.e_srv.insert(0, url)
                self.l_oracle.configure(text=f"연결했어요. 휴대폰에서 {url} 에 들어가 아래 6자리를 넣어 주세요.")
                self._show_pair(got)
            try:
                self.after(0, done)
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=work, daemon=True).start()

    def _deploy_server(self):
        """installer\\서버_올리기.bat 을 새 창으로 엶 (지훈님이 직접 누른 때만)."""
        import subprocess
        from pathlib import Path
        bat = Path(__file__).resolve().parent.parent / "installer" / "서버_올리기.bat"
        if not bat.exists() or sys.platform != "win32":
            messagebox.showinfo("서버 올리기", "서버 올리기 파일을 찾지 못했어요. 업데이트 뒤에 다시 눌러 주세요.")
            return
        subprocess.Popen(["cmd", "/c", "start", "", str(bat)], cwd=str(bat.parent))

    @staticmethod
    def _inbox_state() -> str:
        try:
            import time as _t
            import phone_inbox
            st = phone_inbox.load_state()
        except Exception:  # noqa: BLE001
            return ""
        if not st.get("last_read"):
            return "아직 읽은 적 없어요 (비서가 켜지고 1~2분 뒤부터 읽어요)."
        ago = int((_t.time() - float(st["last_read"])) // 60)
        msg = f"마지막으로 읽은 때: {ago}분 전"
        if st.get("last_error"):
            msg += f" (못 읽음: {st['last_error']})"
        if st.get("last_cmd"):
            msg += f", 마지막 부탁 실행: {int((_t.time() - float(st['last_cmd'])) // 60)}분 전"
        return msg

    def _phone_on(self):
        """'휴대폰에서 쓰기 켜기' (부품이 없으면 '부품 설치하고 켜기'로 바뀌고, 그걸 눌러야 설치)."""
        import threading
        import phone_local
        install = self._phone_install
        self.b_phone.state(["disabled"])
        self.l_phone.configure(text="확인하는 중…")

        def say(msg):
            try:
                self.after(0, lambda: self.l_phone.configure(text=msg))
            except Exception:  # noqa: BLE001
                pass

        def work():
            try:
                res = phone_local.setup(progress=say, install=install)
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "msg": f"켜지 못했어요 ({type(e).__name__}). 다시 눌러 주세요.", "need": ""}
            try:
                self.after(0, lambda: self._phone_done(res))
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=work, daemon=True).start()

    def _phone_done(self, res):
        self.b_phone.state(["!disabled"])
        self.l_phone.configure(text=res.get("msg", ""))
        self._phone_install = res.get("need") == "install"
        self.b_phone.configure(text="부품 설치하고 켜기" if self._phone_install else "휴대폰에서 쓰기 켜기")
        if not res.get("ok"):
            return
        self.s["phone_local"] = True
        self.s["server_url"] = "http://127.0.0.1:8787"
        if hasattr(self, "e_srv"):
            self.e_srv.delete(0, "end")
            self.e_srv.insert(0, "http://127.0.0.1:8787")
        if hasattr(self, "e_srvtok"):
            import fallback_ai
            self._srv_old = fallback_ai.api_key("CLAUDE_SERVER_TOKEN")
            self.e_srvtok.delete(0, "end")
            self.e_srvtok.insert(0, self._srv_old)
        self.b_phone.configure(text="휴대폰 번호 다시 받기")
        self._show_phone_code(res.get("code"))

    def _show_phone_code(self, got):
        if getattr(self, "_phone_job", None):
            self.after_cancel(self._phone_job)
            self._phone_job = None
        if not got:
            self.l_phonecode.configure(text="휴대폰 번호를 못 받았어요. 버튼을 한 번 더 눌러 주세요.")
            return
        code, left = got

        def tick(n=left):
            if n <= 0:
                self.l_phonecode.configure(text="번호 시간이 지났어요. 버튼을 다시 눌러 주세요.")
                self._phone_job = None
                return
            self.l_phonecode.configure(text=f"휴대폰 연결 번호  {code[:3]} {code[3:]}   ({n // 60}:{n % 60:02d})")
            self._phone_job = self.after(1000, tick, n - 1)
        tick()

    def _pair_code(self):
        """서버에서 6자리 연결 번호를 받아 보여 줌 (창이 멈추지 않게 따로 받음)."""
        import threading
        import server_link
        url, tok = self.e_srv.get().strip(), self.e_srvtok.get().strip()
        if not server_link.http_url(url) or not tok:
            self.l_pair.configure(text="https 로 시작하는 서버 주소와 접속 열쇠를 먼저 넣어 주세요.")
            return
        self.l_pair.configure(text="받는 중…")
        self.b_pair.state(["disabled"])

        def work():
            got = server_link.pair_code(url, tok)
            try:
                self.after(0, lambda: self._show_pair(got))
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=work, daemon=True).start()

    def _show_pair(self, got):
        self.b_pair.state(["!disabled"])
        if self._pair_job:
            self.after_cancel(self._pair_job)
            self._pair_job = None
        if not got:
            self.l_pair.configure(text="번호를 못 받았어요. 서버 주소와 열쇠를 확인해 주세요.")
            return
        code, left = got

        def tick(n=left):
            if n <= 0:
                self.l_pair.configure(text="시간이 지났어요. 다시 받아 주세요.")
                self._pair_job = None
                return
            self.l_pair.configure(text=f"{code[:3]} {code[3:]}   ({n // 60}:{n % 60:02d})")
            self._pair_job = self.after(1000, tick, n - 1)
        tick()

    def _voice_stats(self):
        try:
            import voice_learn
            n, sec = voice_learn.sample_stats()
            pairs = len(voice_learn.load())
            self.l_vl.configure(text=f"기억한 고친 말 {pairs}개 · 모은 녹음 {n}개 ({int(sec // 60)}분 {int(sec % 60)}초)")
        except Exception:  # noqa: BLE001
            self.l_vl.configure(text="")

    def _heard_stats(self):
        try:
            import heard_log
            import live_vocab
            n = len(live_vocab.taught())
            self.l_heard.configure(text=heard_log.summary() + (f" 가르친 이름 {n}개." if n else ""))
        except Exception:  # noqa: BLE001
            self.l_heard.configure(text="")

    def _heard_copy(self):
        import heard_log
        self.clipboard_clear()
        self.clipboard_append(heard_log.report())
        self.update()
        self.l_heard.configure(text="복사했어요. 채팅에 붙여 넣으면 무엇을 어떻게 들었는지 볼 수 있어요.")

    def _heard_clear(self):
        if not messagebox.askyesno("잘못 들은 말", "들은 말 기록을 모두 지울까요? 되돌릴 수 없어요."):
            return
        import heard_log
        heard_log.clear()
        self._heard_stats()

    def _forget_voice(self):
        if not messagebox.askyesno("목소리 맞춤 학습", "기억한 고친 말과 모은 녹음을 모두 지울까요? 되돌릴 수 없어요."):
            return
        import voice_learn
        voice_learn.forget_all()
        voice_learn.delete_samples()
        self._voice_stats()

    def _test_deepgram(self):
        import stt_deepgram
        key = self.e_dg.get().strip()
        if not key:
            self.l_dg.configure(text="키를 먼저 붙여 넣어 주세요.")
            return
        self.l_dg.configure(text="확인하는 중…")

        def run():
            ok, msg = stt_deepgram.check(key)
            self.root.after(0, lambda: self.l_dg.configure(text=msg))
        threading.Thread(target=run, daemon=True).start()

    # ---------- 앱·게임 ----------
    def _tab_apps(self, nb):
        t = self._card(self._page(nb, "앱·게임"), pad=self.px(8))
        ttk.Label(t, text="\"클로드, 마크 켜줘\"처럼 부를 이름과 실행할 파일을 정해요. 경로를 비워 두면 시작 메뉴에서 찾아요.",
                  style="Sub.TLabel", wraplength=560).pack(anchor="w", padx=16, pady=(12, 6))
        cols = ("name", "aliases", "target", "type")
        self.tree = self._boxed(t, lambda box: ttk.Treeview(box, columns=cols, show="headings", height=10),
                                fill_both=True)
        for c, w, h in (("name", 110, "이름"), ("aliases", 170, "부르는 말"), ("target", 200, "실행 경로"), ("type", 50, "종류")):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True, padx=16)
        for a in self.s.get("apps", []):
            self._tree_put(a)
        bar = ttk.Frame(t)
        bar.pack(fill="x", padx=16, pady=8)
        self._btn(bar, "추가", self._app_add).pack(side="left")
        self._btn(bar, "고치기", self._app_edit).pack(side="left", padx=6)
        self._btn(bar, "지우기", self._app_del).pack(side="left")

    def _tree_put(self, a, item=None):
        vals = (a.get("name", ""), ", ".join(a.get("aliases", [])), a.get("target", ""),
                "게임" if a.get("type") == "game" else "앱")
        if item:
            self.tree.item(item, values=vals)
        else:
            self.tree.insert("", "end", values=vals)

    def _apps_from_tree(self) -> list[dict]:
        out = []
        for it in self.tree.get_children():
            name, aliases, target, typ = self.tree.item(it, "values")
            al = [x.strip() for x in str(aliases).split(",") if x.strip()]
            out.append({"name": name, "aliases": al or [name], "target": target,
                        "type": "game" if typ == "게임" else "app"})
        return out

    def _app_dialog(self, init: dict | None = None) -> dict | None:
        init = init or {"name": "", "aliases": [], "target": "", "type": "app"}
        d = tk.Toplevel(self.root, bg=CARD)
        d.title("앱·게임")
        d.transient(self.root)
        d.grab_set()
        res: dict = {}

        def field(label, value):
            ttk.Label(d, text=label).pack(anchor="w", padx=14, pady=(10, 2))
            e = self._entry(d, value, width=48)
            e.pack(padx=14, fill="x")
            return e
        e_name = field("이름 (예: 마인크래프트)", init["name"])
        e_al = field("부르는 말, 쉼표로 구분 (예: 마크, 마인크래프트)", ", ".join(init.get("aliases", [])))
        e_tg = field("실행 경로나 주소 (비우면 시작 메뉴에서 찾음)", init.get("target", ""))

        def browse():
            p = filedialog.askopenfilename(parent=d, filetypes=[("실행 파일", "*.exe *.lnk *.url *.bat"), ("모든 파일", "*.*")])
            if p:
                e_tg.delete(0, "end")
                e_tg.insert(0, p)
        self._btn(d, "파일 찾기", browse).pack(anchor="w", padx=14, pady=6)
        v_game = tk.BooleanVar(value=init.get("type") == "game")
        self._check(d, "게임이에요 (\"게임 켜줘\" 하면 목록에 나와요)", v_game).pack(anchor="w", padx=14)

        def ok():
            name = e_name.get().strip()
            if not name:
                messagebox.showwarning("앱·게임", "이름을 적어 주세요.", parent=d)
                return
            res.update(name=name, aliases=[x.strip() for x in e_al.get().split(",") if x.strip()] or [name],
                       target=e_tg.get().strip(), type="game" if v_game.get() else "app")
            d.destroy()
        bar = ttk.Frame(d)
        bar.pack(fill="x", padx=14, pady=12)
        self._btn(bar, "확인", ok, primary=True).pack(side="right")
        self._btn(bar, "취소", d.destroy).pack(side="right", padx=6)
        self.root.wait_window(d)
        return res or None

    def _app_add(self):
        a = self._app_dialog()
        if a:
            self._tree_put(a)

    def _app_edit(self):
        sel = self.tree.selection()
        if not sel:
            return
        name, aliases, target, typ = self.tree.item(sel[0], "values")
        a = self._app_dialog({"name": name, "aliases": [x.strip() for x in str(aliases).split(",") if x.strip()],
                              "target": target, "type": "game" if typ == "게임" else "app"})
        if a:
            self._tree_put(a, sel[0])

    def _app_del(self):
        for it in self.tree.selection():
            self.tree.delete(it)

    # ---------- 배운 명령 ----------
    def _tab_learned(self, nb):
        t = self._card(self._page(nb, "배운 명령"), pad=self.px(8))
        ttk.Label(t, text="\"클로드, 새 명령 배워\" 하고 알려 주신 명령이에요. 정해진 동작(웹 열기, 앱 켜기, 단축키 등)만 "
                          "할 수 있어서, 인터넷 코드를 몰래 실행하지 않아요.",
                  style="Sub.TLabel", wraplength=560).pack(anchor="w", padx=16, pady=(12, 6))
        self.lb = self._boxed(t, lambda box: tk.Listbox(box, bg=FIELD, fg=FG, relief="flat", font=_font(10),
                                                        selectbackground=PICK_LIST, height=14, highlightthickness=0,
                                                        bd=0, activestyle="none"), fill_both=True)
        self.lb.pack(fill="both", expand=True, padx=16)
        self._learned_refresh()
        bar = ttk.Frame(t)
        bar.pack(fill="x", padx=16, pady=8)
        self._btn(bar, "선택한 명령 지우기", self._learned_del).pack(side="left")

    def _learned_refresh(self):
        import learned
        self.lb.delete(0, "end")
        self._learned = learned.load()
        for c in self._learned:
            trig = " / ".join(c.get("triggers", [])[:3])
            self.lb.insert("end", f"{c.get('name', '')}  —  \"{trig}\"")

    def _learned_del(self):
        import learned
        sel = self.lb.curselection()
        if not sel:
            return
        name = self._learned[sel[0]].get("name", "")
        if messagebox.askyesno("배운 명령", f"'{name}' 명령을 지울까요?"):
            learned.remove(name)
            self._learned_refresh()

    # ---------- 저장 ----------
    def save(self):
        """'저장하고 적용': 어디서 오류가 나도 조용히 멈추지 않게 (창 없이 켜져서 오류가 안 보였음)."""
        if getattr(self, "_saving", False):
            return
        self._saving = True
        try:
            self._save_inner()
        except Exception as e:  # noqa: BLE001
            import traceback
            try:
                from config import data_dir
                d = data_dir() / "logs"
                d.mkdir(parents=True, exist_ok=True)
                with open(d / "settings_error.log", "a", encoding="utf-8") as f:
                    f.write(traceback.format_exc() + "\n")
            except Exception:  # noqa: BLE001
                pass
            try:
                messagebox.showerror("클로드 음성비서",
                                     f"저장하다가 문제가 생겼어요.\n{type(e).__name__}: {e}\n\n"
                                     "기록(logs\\settings_error.log)에 남겨 뒀어요.")
            except Exception:  # noqa: BLE001
                pass
        finally:
            self._saving = False

    def _save_inner(self):
        import fallback_ai as fb   # 함수 안 아래쪽에서도 import 해서, 맨 위에서 안 하면 'fb' 오류로 저장이 통째로 멈췄음
        s = load_settings()
        s["user_name"] = self.e_name.get().strip()
        s["anthropic_api_key"] = self.e_key.get().strip()
        s["claude_model"] = self._combo_value(self.cb_model, MODELS)
        s["claude_web_search"] = bool(self.v_web.get())
        s["claude_fast"] = bool(self.v_fast.get())
        s["auto_update"] = bool(self.v_autoupd.get())
        s["computer_control"] = bool(self.v_control.get())
        s["remember_actions"] = bool(self.v_remember.get())
        s["allow_booking"] = bool(self.v_booking.get())
        s["screen_ask"] = bool(self.v_screen_ask.get())
        s["remember_history"] = bool(self.v_history.get())
        s["memo_to_ai"] = bool(self.v_memo_ai.get())
        s["notify_enabled"] = bool(self.v_notify.get())
        s["notify_speak"] = bool(self.v_notify_speak.get())
        s["notify_apps"] = self.v_notify_apps.get().strip()
        if s["notify_apps"] != str(self.s.get("notify_apps", "")):
            s["notify_apps_chosen"] = True   # 직접 고친 값은 앞으로 기본값이 바뀌어도 그대로
        s["game_quiet"] = bool(self.v_game_quiet.get())
        new_order = ORDERS[max(0, self.cb_order.current())][0]
        if new_order[:3] != [fb.ALIASES.get(x, x) for x in (self.s.get("ai_order") or fb.DEFAULT_ORDER)][:3]:
            s["ai_order_chosen"] = True       # 직접 바꾼 순서는 기본값이 바뀌어도 지킴
        s["ai_order"] = new_order
        s["claude_pro_enabled"] = bool(self.v_pro.get())
        s["claude_pro_model"] = self._combo_value(self.cb_pro_model, PRO_MODELS)
        s["claude_pro_web_search"] = bool(self.v_pro_web.get())
        s["claude_pro_path"] = self._pro_path
        gem = self.e_gem.get().strip()
        if gem != self._gem_old:
            try:
                import fallback_ai as fb
                fb.save_env_key("GEMINI_API_KEY", gem)
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("Gemini 키", f"키를 저장하지 못했어요.\n{e}")
        dg = self.e_dg.get().strip()
        if dg != self._dg_old:
            try:
                import fallback_ai as fb
                fb.save_env_key("DEEPGRAM_API_KEY", dg)
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("Deepgram 키", f"키를 저장하지 못했어요.\n{e}")
        s["deepgram"] = bool(self.v_dg.get())
        if hasattr(self, "e_srv"):
            url = self.e_srv.get().strip()
            if url and not url.startswith(("https://", "http://")):
                url = "https://" + url
            s["server_url"] = url
            tok = self.e_srvtok.get().strip()
            if tok != self._srv_old:
                try:
                    import fallback_ai as fb
                    fb.save_env_key("CLAUDE_SERVER_TOKEN", tok)
                except Exception as e:  # noqa: BLE001
                    messagebox.showerror("서버 열쇠", f"열쇠를 저장하지 못했어요.\n{e}")
        if hasattr(self, "v_inbox"):
            s["phone_inbox"] = bool(self.v_inbox.get())
        s["voice_learn"] = bool(self.v_vlearn.get())
        s["heard_log"] = bool(self.v_heard.get())
        if self.v_vsamples.get():
            s["voice_samples"] = True
        elif s.get("voice_samples") is True:
            s["voice_samples"] = False
        s["ui_shape"] = self.v_shape.get()
        s["notch_style"] = self.v_notch.get()
        s["notch_look"] = self.v_look.get()
        if abs(self._size_value() - self._size_loaded) > 0.005:   # 직접 움직였을 때만 저장 (안 건드리면 기본값을 따름)
            s["notch_size"] = self._size_value()
            s["notch_size_chosen"] = True
        if self.v_look.get() != self.s.get("notch_look", "strands"):
            s["notch_look_chosen"] = True      # 직접 고른 모양은 기본값이 바뀌어도 그대로 지킴
        s["tts_volume"] = round(float(self.v_vol.get()), 2)
        s["end_silence_sec"] = round(float(self.v_endsil.get()), 2)
        s["show_overlay"] = bool(self.v_overlay.get())
        s["overlay_mode"] = "popup" if self.v_popup.get() else "notch"
        s["mic_device"] = self._combo_value(self.cb_mic, self.mic_pairs)
        s["wake_sensitivity"] = round(float(self.v_sens.get()), 2)
        s["mic_sensitivity"] = round(float(self.v_micsens.get()), 2)
        s["auto_tune"] = bool(self.v_auto_tune.get())
        s.pop("clap_wake", None)  # 박수로 부르기는 뺐음
        try:
            s["conversation_timeout_sec"] = max(10, min(90, int(self.v_timeout.get())))
        except (tk.TclError, ValueError):
            pass
        stt = self._combo_value(self.cb_stt, STT)
        if stt == "vosk":
            s["stt_engine"] = "vosk"
        else:
            s["stt_engine"], s["whisper_model"] = "whisper", stt.split(":", 1)[1]
        s["tts_voice"], s["tts_rate"], s["tts_pitch"] = self._voice_choice()
        s["echo_cancel"] = bool(self.v_aec.get())
        s["barge_in"] = bool(self.v_barge.get())
        s["barge_stop_word"] = self._combo_value(self.cb_stopword, STOP_WORD)
        s["notify_voice"] = self._combo_value(self.cb_notify_voice, NOTIFY_VOICE)
        s["notify_mode"] = "chosen" if self.v_notify_online.get() else "pc"
        s["apps"] = self._apps_from_tree()
        s["_seen_setup"] = True
        save_settings(s)
        try:
            import install_tools
            install_tools.set_autostart(bool(self.v_auto.get()))
        except Exception:
            pass
        restarted = False
        try:
            from main import request_restart
            restarted = request_restart()
        except Exception:
            pass
        msg = "저장했어요. 비서가 새 설정으로 다시 시작해요." if restarted else \
            "저장했어요. 비서를 켜면 새 설정으로 시작해요."
        messagebox.showinfo("클로드 음성비서", msg)
        self.root.destroy()


def main():
    try:
        os.chdir(str(Path.home()))   # 프로그램 폴더를 잡고 있지 않게 (업데이트 교체 방해 방지)
    except OSError:
        pass
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:
        pass
    root = tk.Tk()
    try:
        SettingsWindow(root)
    except Exception:
        # 창 없이(pythonw) 켜져서 오류가 안 보이면 '설정이 안 열림'만 남으니 기록하고 알림
        import traceback
        try:
            from config import data_dir
            d = data_dir() / "logs"
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "settings_crash.log", "a", encoding="utf-8") as f:
                f.write(traceback.format_exc() + "\n")
        except OSError:
            pass
        messagebox.showerror("클로드 음성비서", "설정 창을 여는 중 오류가 났어요. 기록을 남겼어요.")
        root.destroy()
        return
    root.mainloop()


if __name__ == "__main__":
    main()
