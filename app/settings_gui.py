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
VOICES = [
    ("ko-KR-SunHiNeural", "선희 (여성, 기본)"),
    ("ko-KR-InJoonNeural", "인준 (남성)"),
    ("ko-KR-HyunsuMultilingualNeural", "현수 (남성, 다국어)"),
]
STT = [
    ("whisper:base", "빠름 (정확도 보통, 메모리 적게)"),
    ("whisper:small", "보통 (추천)"),
    ("whisper:medium", "정확함 (느림, 메모리 많이)"),
    ("whisper:large-v3-turbo", "가장 정확함 (더 느림, 처음 한 번 1.6GB 받음)"),
    ("whisper:large-v3-turbo-ko", "한국어 특화 터보 (처음 한 번 3.2GB 받음)"),
    ("vosk", "가장 가벼움 (정확도 낮음)"),
]
CONSOLE_URL = "https://platform.claude.com/"
GEMINI_KEY_URL = "https://aistudio.google.com/apikey"
DEEPGRAM_KEY_URL = "https://console.deepgram.com/"
ORDERS = [
    (["gemini", "claude_pro", "claude_api", "gpt", "grok"], "Gemini 먼저, 막히면 Claude Pro (가장 빠름, 추천)"),
    (["claude_pro", "gemini", "claude_api", "gpt", "grok"], "Claude Pro 먼저, 막히면 Gemini (Claude 우선, 몇 초 느림)"),
    (["claude_api", "gemini", "claude_pro", "gpt", "grok"], "Claude API 먼저 (API 잔액이 있을 때)"),
]
PRO_MODELS = [
    ("haiku", "Haiku (가장 빠름, 추천)"),
    ("sonnet", "Sonnet (더 똑똑함, 조금 느림)"),
    ("opus", "Opus (가장 똑똑함, 가장 느림)"),
]

BG = "#111111"
FG = "#f2f2f2"
SUB = "#9a9a9a"
ACCENT = "#D97757"
FIELD = "#1d1d1d"


def _font(size=10, bold=False):
    import tkinter.font as tkfont
    fams = set(tkfont.families())
    for f in ("Pretendard", "Malgun Gothic", "맑은 고딕", "Noto Sans CJK KR", "Noto Sans KR"):
        if f in fams:
            return (f, size, "bold" if bold else "normal")
    return ("TkDefaultFont", size, "bold" if bold else "normal")


class SettingsWindow:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.s = load_settings()
        root.title("클로드 음성비서 설정")
        root.configure(bg=BG)
        h = min(760, max(480, root.winfo_screenheight() - 100))
        root.geometry(f"640x{h}")
        root.minsize(560, 420)
        self._pages: dict[str, tk.Canvas] = {}
        self._style()

        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=20, pady=(18, 6))
        tk.Label(head, text="●", fg=ACCENT, bg=BG, font=_font(14)).pack(side="left")
        tk.Label(head, text=" 클로드 음성비서", fg=FG, bg=BG, font=_font(15, True)).pack(side="left")
        tk.Label(head, text="  \"클로드\" 하고 부르면 깨어나요", fg=SUB, bg=BG, font=_font(10)).pack(side="left")

        # 아래 버튼 줄은 창이 작아져도 항상 보이게 먼저 바닥에 붙임
        bar = tk.Frame(root, bg=BG)
        bar.pack(side="bottom", fill="x", padx=16, pady=(4, 14))

        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, padx=14, pady=6)
        self.nb = nb
        self._tab_basic(nb)
        self._tab_ai(nb)
        self._tab_voice(nb)
        self._tab_stt(nb)
        self._tab_apps(nb)
        self._tab_learned(nb)
        self._wheel_setup()

        self._btn(bar, "저장하고 적용", self.save, primary=True).pack(side="right")
        self._btn(bar, "닫기", root.destroy).pack(side="right", padx=8)
        self._btn(bar, "업데이트 확인", self._update_click).pack(side="left")
        try:
            import updater
            ver = updater.current_version()
        except Exception:  # noqa: BLE001
            ver = "?"
        self.l_upd = tk.Label(bar, text=f"버전 {ver}", fg=SUB, bg=BG, font=_font(9))
        self.l_upd.pack(side="left", padx=8)

    # ---------- 스크롤 ----------
    def _page(self, nb, title):
        """탭 하나: 내용이 창보다 길면 세로로 스크롤 (마우스 휠 포함)."""
        outer = ttk.Frame(nb)
        nb.add(outer, text=title)
        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0, bd=0, yscrollincrement=20)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)

        def refresh(_e=None):
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), max(inner.winfo_reqheight(), 1)))
            if inner.winfo_reqheight() > canvas.winfo_height() + 1:
                if not sb.winfo_ismapped():
                    sb.pack(side="right", fill="y", before=canvas)
            else:
                if sb.winfo_ismapped():
                    sb.pack_forget()
                canvas.yview_moveto(0)

        inner.bind("<Configure>", refresh)
        canvas.bind("<Configure>", lambda e: (canvas.itemconfigure(win, width=e.width), refresh()))
        self._pages[str(outer)] = canvas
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
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=BG, foreground=FG, fieldbackground=FIELD, font=_font(10))
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background="#1a1a1a", foreground=SUB, padding=(14, 6))
        st.map("TNotebook.Tab", background=[("selected", "#262626")], foreground=[("selected", FG)])
        st.configure("TFrame", background=BG)
        st.configure("TLabel", background=BG, foreground=FG)
        st.configure("Sub.TLabel", background=BG, foreground=SUB, font=_font(9))
        st.configure("TCheckbutton", background=BG, foreground=FG)
        st.map("TCheckbutton", background=[("active", BG)])
        st.configure("TCombobox", fieldbackground=FIELD, background="#2a2a2a", foreground=FG, arrowcolor=FG)
        st.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", FG)])
        st.configure("Treeview", background=FIELD, fieldbackground=FIELD, foreground=FG, rowheight=26)
        st.configure("Treeview.Heading", background="#262626", foreground=FG)
        st.configure("Horizontal.TScale", background=BG)

    def _btn(self, parent, text, cmd, primary=False):
        return tk.Button(parent, text=text, command=cmd, relief="flat", bd=0, cursor="hand2",
                         padx=14, pady=6, font=_font(10, primary),
                         bg=ACCENT if primary else "#2a2a2a", fg="#ffffff" if primary else FG,
                         activebackground="#c5654a" if primary else "#333333", activeforeground="#ffffff")

    def _entry(self, parent, value="", show=None, width=40):
        e = tk.Entry(parent, bg=FIELD, fg=FG, insertbackground=FG, relief="flat", width=width,
                     font=_font(10), show=show or "")
        e.insert(0, value)
        return e

    def _row(self, parent, label, hint=None):
        f = ttk.Frame(parent)
        f.pack(fill="x", padx=16, pady=(12, 0))
        ttk.Label(f, text=label, font=_font(10, True)).pack(anchor="w")
        if hint:
            ttk.Label(f, text=hint, style="Sub.TLabel", wraplength=540, justify="left").pack(anchor="w")
        body = ttk.Frame(f)
        body.pack(fill="x", pady=(4, 0))
        return body

    @staticmethod
    def _combo(parent, pairs, current):
        labels = [p[1] for p in pairs]
        cb = ttk.Combobox(parent, values=labels, state="readonly", width=38)
        idx = next((i for i, p in enumerate(pairs) if p[0] == current), 0)
        cb.current(idx)
        return cb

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
        ttk.Checkbutton(r, text="필요하면 인터넷 검색해서 답하기 (날씨·뉴스 등)", variable=self.v_web).pack(anchor="w", pady=(6, 0))
        self.v_fast = tk.BooleanVar(value=bool(self.s.get("claude_fast", False)))
        ttk.Checkbutton(r, text="빠른 모드 (Opus 5.5 대답이 더 빨라지지만 요금이 2배)", variable=self.v_fast).pack(anchor="w")

        r = self._row(t, "화면 표시", "부르면 주 모니터 위쪽 가운데에 작은 노치로 떠요. 마우스로 끌어 내리면 작은 팝업 창으로 떨어져요.")
        self.v_overlay = tk.BooleanVar(value=bool(self.s.get("show_overlay", True)))
        ttk.Checkbutton(r, text="노치 표시하기", variable=self.v_overlay).pack(anchor="w")
        self.v_popup = tk.BooleanVar(value=self.s.get("overlay_mode") == "popup")
        ttk.Checkbutton(r, text="처음부터 팝업 창으로 보기", variable=self.v_popup).pack(anchor="w")

        r = self._row(t, "윈도우 켤 때 자동 실행")
        self.v_auto = tk.BooleanVar(value=self._autostart_state())
        ttk.Checkbutton(r, text="컴퓨터 켜면 뒤에서 조용히 시작하기", variable=self.v_auto).pack(anchor="w")
        self.v_autoupd = tk.BooleanVar(value=bool(self.s.get("auto_update", True)))
        ttk.Checkbutton(r, text="새 버전이 나오면 비서가 쉴 때 알아서 바꾸기", variable=self.v_autoupd).pack(anchor="w")

        r = self._row(t, "화면 직접 조작", "명령으로 안 되는 일은 화면을 보면서 마우스·키보드로 직접 해요. "
                      "결제·비밀번호·약관 동의는 언제나 지훈님이 직접 해요. 보내기·삭제는 말로 여쭤본 뒤에 해요.")
        self.v_control = tk.BooleanVar(value=bool(self.s.get("computer_control", True)))
        ttk.Checkbutton(r, text="화면 보고 직접 조작하기", variable=self.v_control).pack(anchor="w")
        self.v_remember = tk.BooleanVar(value=bool(self.s.get("remember_actions", True)))
        ttk.Checkbutton(r, text="한 번 해 본 순서는 기억했다가 바로 다시 하기", variable=self.v_remember).pack(anchor="w")
        self.v_booking = tk.BooleanVar(value=bool(self.s.get("allow_booking", False)))
        ttk.Checkbutton(r, text="예약 허용 (예약 확정 직전에 한 번 더 말로 여쭤봐요)", variable=self.v_booking).pack(anchor="w")

        r = self._row(t, "화면 보고 답하기·최근 기록",
                      "\"이거 뭐야\", \"번역해 줘\" 하면 앞에 있는 창만 찍어서 대답 AI 에 보여 줘요. 사진은 저장하지 않고, "
                      "은행·결제·비밀번호 창은 보내지 않아요. 최근 기록은 비서가 튼 영상·검색·연 프로그램만 이 PC 에 30일 남겨요. "
                      "\"기록 지워\" 하면 지워요.")
        self.v_screen_ask = tk.BooleanVar(value=bool(self.s.get("screen_ask", True)))
        ttk.Checkbutton(r, text="\"이거 뭐야\" 하면 화면 보고 답하기", variable=self.v_screen_ask).pack(anchor="w")
        self.v_history = tk.BooleanVar(value=bool(self.s.get("remember_history", True)))
        ttk.Checkbutton(r, text="최근에 한 일 기억하기 (\"아까 보던 영상 다시\")", variable=self.v_history).pack(anchor="w")

        r = self._row(t, "알림 읽어 주기·게임 중 방해 금지",
                      "카톡·디스코드 같은 앱 알림이 오면 노치에 띄우고 읽어 드려요. 카톡 창이나 채팅방은 절대 열지 않아서 "
                      "읽음 표시(1)가 그대로 남아요. 알림 내용은 이 PC 밖으로 보내지 않아요. "
                      "게임 중에는 알림·노치를 멈췄다가 끝나면 몇 개 왔는지만 알려 드려요.")
        self.v_notify = tk.BooleanVar(value=bool(self.s.get("notify_enabled", True)))
        ttk.Checkbutton(r, text="알림 오면 읽어 주기", variable=self.v_notify).pack(anchor="w")
        self.v_notify_speak = tk.BooleanVar(value=bool(self.s.get("notify_speak", True)))
        ttk.Checkbutton(r, text="소리 내서 읽기 (끄면 노치에만 띄움)", variable=self.v_notify_speak).pack(anchor="w")
        ttk.Label(r, text="읽을 앱 (쉼표로 구분, 비우면 전부. 예: 카카오톡, 디스코드)").pack(anchor="w", pady=(6, 0))
        self.v_notify_apps = tk.StringVar(value=str(self.s.get("notify_apps", "")))
        ttk.Entry(r, textvariable=self.v_notify_apps).pack(fill="x")
        self.v_game_quiet = tk.BooleanVar(value=bool(self.s.get("game_quiet", True)))
        ttk.Checkbutton(r, text="게임 중에는 방해하지 않기", variable=self.v_game_quiet).pack(anchor="w", pady=(6, 0))

    # ---------- 대답 AI ----------
    def _tab_ai(self, nb):
        import fallback_ai as fb
        t = self._page(nb, "대답 AI")

        r = self._row(t, "대답 순서",
                      "명령이 아닌 질문에 대답할 AI 순서예요. 앞의 AI 가 막히면(잔액 부족, 로그인 안 됨, 한도, 오류) "
                      "말하기 전에 바로 다음으로 넘어가요. 노치에 어느 AI 가 대답했는지 작게 보여요.")
        cur = [fb.ALIASES.get(x, x) for x in (self.s.get("ai_order") or fb.DEFAULT_ORDER)]
        idx = next((i for i, o in enumerate(ORDERS) if o[0][:3] == cur[:3]), 0)
        self.cb_order = ttk.Combobox(r, values=[o[1] for o in ORDERS], state="readonly", width=52)
        self.cb_order.current(idx)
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
        ttk.Checkbutton(r, text="Claude Pro 로 대답하기", variable=self.v_pro).pack(anchor="w")
        self.cb_pro_model = self._combo(r, PRO_MODELS, self.s.get("claude_pro_model", "haiku"))
        self.cb_pro_model.pack(anchor="w", pady=(4, 0))
        self.v_pro_web = tk.BooleanVar(value=bool(self.s.get("claude_pro_web_search", True)))
        ttk.Checkbutton(r, text="필요하면 인터넷 검색해서 답하기 (조금 더 느려짐)", variable=self.v_pro_web).pack(anchor="w", pady=(4, 0))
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

        r = self._row(t, "호출어 민감도", "높이면 잘못 깨어나는 일이 줄고, 낮추면 작게 불러도 잘 깨어나요.")
        self.v_sens = tk.DoubleVar(value=float(self.s.get("wake_sensitivity", 0.75)))
        row = ttk.Frame(r)
        row.pack(fill="x")
        ttk.Label(row, text="잘 깨어남", style="Sub.TLabel").pack(side="left")
        ttk.Scale(row, from_=0.55, to=0.95, variable=self.v_sens, length=300).pack(side="left", padx=8)
        ttk.Label(row, text="신중하게", style="Sub.TLabel").pack(side="left")

        r = self._row(t, "말 끝 알아채는 속도", "짧을수록 빨리 대답해요. 말하다 중간에 끊기면 조금 늘려 주세요.")
        self.v_endsil = tk.DoubleVar(value=float(self.s.get("end_silence_sec", 0.8)))
        row = ttk.Frame(r)
        row.pack(fill="x")
        ttk.Label(row, text="빠르게", style="Sub.TLabel").pack(side="left")
        ttk.Scale(row, from_=0.3, to=2.0, variable=self.v_endsil, length=300).pack(side="left", padx=8)
        ttk.Label(row, text="여유 있게", style="Sub.TLabel").pack(side="left")

        r = self._row(t, "대화 끝내는 시간", "아무 말 없이 이 시간이 지나면 대화를 끝내고 다시 기다려요.")
        self.v_timeout = tk.IntVar(value=int(self.s.get("conversation_timeout_sec", 25)))
        row = ttk.Frame(r)
        row.pack(fill="x")
        ttk.Spinbox(row, from_=10, to=90, increment=5, textvariable=self.v_timeout, width=6).pack(side="left")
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
        ttk.Scale(row, from_=0.1, to=1.0, variable=self.v_vol, length=300).pack(side="left", padx=8)
        ttk.Label(row, text="크게", style="Sub.TLabel").pack(side="left")

        r = self._row(t, "목소리")
        row = ttk.Frame(r)
        row.pack(fill="x")
        self.cb_voice = self._combo(row, VOICES, self.s.get("tts_voice", "ko-KR-SunHiNeural"))
        self.cb_voice.pack(side="left")
        self._btn(row, "들어보기", self._preview_voice).pack(side="left", padx=8)

    def _preview_voice(self):
        voice = self._combo_value(self.cb_voice, VOICES)
        name = self.e_name.get().strip()

        def run():
            try:
                from tts import Speaker
                Speaker(voice, self.s.get("tts_rate", "+10%"), float(self.v_vol.get())).say(f"네, {name}님. 이 목소리로 대답할게요." if name else "네. 이 목소리로 대답할게요.")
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
        ttk.Checkbutton(r, text="키가 있으면 Deepgram 으로 받아쓰기", variable=self.v_dg).pack(anchor="w")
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
        ttk.Checkbutton(r, text="고쳐 말한 말 기억하기", variable=self.v_vlearn).pack(anchor="w")
        self.v_vsamples = tk.BooleanVar(value=self.s.get("voice_samples") is True)
        ttk.Checkbutton(r, text="잘못 알아들은 녹음을 이 PC 안에 모으기", variable=self.v_vsamples).pack(anchor="w")
        self.l_vl = ttk.Label(r, text="", style="Sub.TLabel")
        self.l_vl.pack(anchor="w", pady=(4, 0))
        self._btn(r, "고친 말·녹음 모두 지우기", self._forget_voice).pack(anchor="w", pady=(4, 0))
        self._voice_stats()

    def _voice_stats(self):
        try:
            import voice_learn
            n, sec = voice_learn.sample_stats()
            pairs = len(voice_learn.load())
            self.l_vl.configure(text=f"기억한 고친 말 {pairs}개 · 모은 녹음 {n}개 ({int(sec // 60)}분 {int(sec % 60)}초)")
        except Exception:  # noqa: BLE001
            self.l_vl.configure(text="")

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
        t = self._page(nb, "앱·게임")
        ttk.Label(t, text="\"클로드, 마크 켜줘\"처럼 부를 이름과 실행할 파일을 정해요. 경로를 비워 두면 시작 메뉴에서 찾아요.",
                  style="Sub.TLabel", wraplength=560).pack(anchor="w", padx=16, pady=(12, 6))
        cols = ("name", "aliases", "target", "type")
        self.tree = ttk.Treeview(t, columns=cols, show="headings", height=10)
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
        d = tk.Toplevel(self.root, bg=BG)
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
        ttk.Checkbutton(d, text="게임이에요 (\"게임 켜줘\" 하면 목록에 나와요)", variable=v_game).pack(anchor="w", padx=14)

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
        t = self._page(nb, "배운 명령")
        ttk.Label(t, text="\"클로드, 새 명령 배워\" 하고 알려 주신 명령이에요. 정해진 동작(웹 열기, 앱 켜기, 단축키 등)만 "
                          "할 수 있어서, 인터넷 코드를 몰래 실행하지 않아요.",
                  style="Sub.TLabel", wraplength=560).pack(anchor="w", padx=16, pady=(12, 6))
        self.lb = tk.Listbox(t, bg=FIELD, fg=FG, relief="flat", font=_font(10), selectbackground=ACCENT, height=14)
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
        s["notify_enabled"] = bool(self.v_notify.get())
        s["notify_speak"] = bool(self.v_notify_speak.get())
        s["notify_apps"] = self.v_notify_apps.get().strip()
        s["game_quiet"] = bool(self.v_game_quiet.get())
        s["ai_order"] = ORDERS[max(0, self.cb_order.current())][0]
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
        s["voice_learn"] = bool(self.v_vlearn.get())
        if self.v_vsamples.get():
            s["voice_samples"] = True
        elif s.get("voice_samples") is True:
            s["voice_samples"] = False
        s["tts_volume"] = round(float(self.v_vol.get()), 2)
        s["end_silence_sec"] = round(float(self.v_endsil.get()), 2)
        s["show_overlay"] = bool(self.v_overlay.get())
        s["overlay_mode"] = "popup" if self.v_popup.get() else "notch"
        s["mic_device"] = self._combo_value(self.cb_mic, self.mic_pairs)
        s["wake_sensitivity"] = round(float(self.v_sens.get()), 2)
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
        s["tts_voice"] = self._combo_value(self.cb_voice, VOICES)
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
    SettingsWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
