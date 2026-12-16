"""휴대폰에서 쓰기 (집 PC + Tailscale, 무료).

클로드 서버(hub.py)를 이 PC 안(127.0.0.1:8787)에서만 켜고, Tailscale 'serve' 로
지훈님 기기끼리만(tailnet 안에서만) https://<PC이름>.<tailnet>.ts.net 주소로 엽니다.
- 인터넷 전체에는 열지 않음 (공유기 포트도 열지 않음). Tailscale 'funnel' 은 쓰지 않음.
- 서버 접속 열쇠는 이 PC 안 파일에서 .env 로만 옮기고, 화면·로그에 적지 않음.
- 필요한 부품(aiohttp)은 지훈님이 '부품 설치하고 켜기'를 눌렀을 때만 설치.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

log = logging.getLogger("phone_local")

PORT = 8787
LOCAL = f"http://127.0.0.1:{PORT}"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
CONSENT = re.compile(r"https://login\.tailscale\.com/\S+")
KEY_NAMES = ("DEEPGRAM_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY")
DOWNLOAD = "https://tailscale.com/download/windows"


# ------------------------------------------------------------------ 위치
def prog_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def server_src() -> Path | None:
    """업데이트 묶음 안의 서버 코드 (installer/server), 개발 중에는 저장소의 server/."""
    for p in (prog_dir() / "installer" / "server", prog_dir() / "server"):
        if (p / "hub.py").exists():
            return p
    return None


def server_data() -> Path:
    from config import data_dir
    p = data_dir() / "server"
    p.mkdir(parents=True, exist_ok=True)
    return p


def code_dir() -> Path:
    """서버 코드를 데이터 폴더로 복사해서 돌림 (업데이트가 program 폴더를 바꿔 끼울 때 막히지 않게)."""
    return server_data() / "code"


def python_exe() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        return str(exe.with_name("python.exe"))
    return str(exe)


# ------------------------------------------------------------------ 부품
def has_aiohttp() -> bool:
    return importlib.util.find_spec("aiohttp") is not None


def install_aiohttp(run=subprocess.run) -> bool:
    """지훈님이 '부품 설치하고 켜기'를 눌렀을 때만 부름. aiohttp (Apache-2.0)."""
    try:
        r = run([python_exe(), "-m", "pip", "install", "--disable-pip-version-check", "aiohttp>=3.9"],
                capture_output=True, text=True, timeout=600, creationflags=NO_WINDOW)
        ok = r.returncode == 0
    except Exception as e:  # noqa: BLE001
        log.warning("aiohttp 설치 실패: %s", type(e).__name__)
        return False
    importlib.invalidate_caches()
    return ok


# ------------------------------------------------------------------ Tailscale
def find_tailscale() -> str:
    w = shutil.which("tailscale")
    if w:
        return w
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        p = Path(base) / "Tailscale" / "tailscale.exe"
        if p.exists():
            return str(p)
    return ""


def ts_status(exe: str, run=subprocess.run) -> dict:
    """{'state': 'Running'|'NeedsLogin'|..., 'dns': 'pc.tailxxxx.ts.net'} 또는 {}."""
    try:
        r = run([exe, "status", "--json"], capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW)
        d = json.loads(r.stdout or "{}")
    except Exception as e:  # noqa: BLE001
        log.info("tailscale status 실패: %s", type(e).__name__)
        return {}
    return {"state": str(d.get("BackendState", "")),
            "dns": str((d.get("Self") or {}).get("DNSName", "")).rstrip(".")}


def phone_url(dns: str) -> str:
    dns = (dns or "").strip().rstrip(".")
    return f"https://{dns}" if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.ts\.net", dns or "") else ""


def serve(exe: str, open_url=None, wait: float = 300, popen=subprocess.Popen) -> tuple[bool, bool]:
    """tailscale serve --bg 로 https 443 → 이 PC 안 8787. (성공 여부, 동의 화면을 열었는지).
    tailnet 에서 HTTPS 를 처음 쓰면 Tailscale 이 동의 주소를 보여 주고 기다림 → 브라우저로 열어 줌."""
    if open_url is None:
        import webbrowser
        open_url = webbrowser.open
    try:
        p = popen([exe, "serve", "--bg", "--https=443", LOCAL], stdout=subprocess.PIPE,
                  stderr=subprocess.STDOUT, text=True, creationflags=NO_WINDOW)
    except Exception as e:  # noqa: BLE001
        log.warning("tailscale serve 실행 실패: %s", type(e).__name__)
        return False, False
    opened = []

    def read():
        for line in p.stdout:
            m = CONSENT.search(line)
            if m and not opened:
                opened.append(m.group(0).rstrip(".,)"))
                try:
                    open_url(opened[0])
                except Exception:  # noqa: BLE001
                    pass
    t = threading.Thread(target=read, daemon=True)
    t.start()
    try:
        code = p.wait(timeout=wait)
    except subprocess.TimeoutExpired:
        p.kill()
        return False, bool(opened)
    t.join(timeout=2)
    return code == 0, bool(opened)


# ------------------------------------------------------------------ 서버
def up(url: str | None = None, timeout: float = 3) -> bool:
    try:
        with urllib.request.urlopen((url or LOCAL) + "/healthz", timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def _child_env() -> dict:
    env = dict(os.environ)
    env.update(HOST="127.0.0.1", PORT=str(PORT), CLAUDE_VOICE_DATA=str(server_data()),
               PYTHONIOENCODING="utf-8")
    try:                                   # 이 PC 의 키를 이 PC 안 서버에만 넘김 (값은 기록하지 않음)
        import fallback_ai
        for k in KEY_NAMES:
            v = fallback_ai.api_key(k)
            if v:
                env[k] = v
    except Exception:  # noqa: BLE001
        pass
    return env


def _copy_code() -> Path | None:
    src = server_src()
    if not src:
        return None
    dst = code_dir()                       # code/server + code/app (서버가 옆의 app 폴더를 씀)
    skip = shutil.ignore_patterns("__pycache__", "data", "*.pem", ".env")
    shutil.copytree(src, dst / "server", dirs_exist_ok=True, ignore=skip)
    shutil.copytree(prog_dir() / "app", dst / "app", dirs_exist_ok=True, ignore=skip)
    return dst / "server"


def _pid_file() -> Path:
    return server_data() / "hub.pid"


def start_hub(popen=subprocess.Popen, wait: float = 40, is_up=up) -> bool:
    """이미 켜져 있으면 그대로. 아니면 서버를 숨은 창으로 켜고 켜질 때까지 기다림."""
    if is_up():
        return True
    if not has_aiohttp():
        return False
    code = _copy_code()
    if not code:
        log.warning("서버 코드를 못 찾았어요")
        return False
    logf = open(server_data() / "hub.log", "ab")  # noqa: SIM115 (서버가 끝날 때까지 열어 둠)
    try:
        p = popen([python_exe(), str(code / "hub.py")], cwd=str(server_data()), env=_child_env(),
                  stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        _pid_file().write_text(str(p.pid), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log.warning("서버 켜기 실패: %s", type(e).__name__)
        return False
    end = time.time() + wait
    while time.time() < end:
        if is_up():
            return True
        time.sleep(1)
    return False


def link_pc() -> bool:
    """PC 비서를 이 PC 안 서버에 붙임: 서버가 만든 열쇠를 .env 로 옮기고 주소를 저장 (값은 화면에 안 씀)."""
    f = server_data() / "token"
    try:
        tok = f.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if not tok:
        return False
    import fallback_ai
    from config import load_settings, save_settings
    if fallback_ai.api_key("CLAUDE_SERVER_TOKEN") != tok:
        fallback_ai.save_env_key("CLAUDE_SERVER_TOKEN", tok)
    s = load_settings()
    changed = s.get("server_url") != LOCAL or not s.get("phone_local")
    s["server_url"] = LOCAL
    s["phone_local"] = True
    if changed:
        save_settings(s)
    return True


def phone_code() -> tuple[str, int] | None:
    import fallback_ai
    import server_link
    return server_link.pair_code(LOCAL, fallback_ai.api_key("CLAUDE_SERVER_TOKEN"))


# ------------------------------------------------------------------ 한 번에
def setup(progress=lambda msg: None, install: bool = False) -> dict:
    """'휴대폰에서 쓰기 켜기' 버튼. 돌려주는 값:
    {'ok': bool, 'msg': 보여 줄 말, 'need': 'install'|'tailscale'|'login'|'' , 'url': 휴대폰 주소, 'code': (번호, 초)}"""
    out = {"ok": False, "msg": "", "need": "", "url": "", "code": None}
    if not has_aiohttp():
        if not install:
            out.update(need="install", msg="필요한 부품 하나(aiohttp, 무료 공개 프로그램)를 이 PC에 설치해야 해요. "
                                            "'부품 설치하고 켜기'를 누르면 설치하고 이어서 켜요.")
            return out
        progress("부품(aiohttp) 설치하는 중… 1~2분 걸려요")
        if not install_aiohttp():
            out["msg"] = "부품 설치가 안 됐어요. 인터넷 연결을 확인하고 다시 눌러 주세요."
            return out
    exe = find_tailscale()
    if not exe:
        out.update(need="tailscale", msg=f"Tailscale 이 이 PC에 없어요. {DOWNLOAD} 에서 설치하고 로그인해 주세요.")
        return out
    st = ts_status(exe)
    if st.get("state") != "Running":
        out.update(need="login", msg="Tailscale 이 꺼져 있거나 로그인 전이에요. 작업 표시줄의 Tailscale 아이콘에서 "
                                     "로그인(Log in)하고 다시 눌러 주세요.")
        return out
    url = phone_url(st.get("dns", ""))
    if not url:
        out["msg"] = ("Tailscale 기기 이름을 못 받았어요. Tailscale 관리 화면의 DNS 에서 MagicDNS 가 켜져 있는지 "
                      "확인해 주세요.")
        return out
    progress("서버를 켜는 중…")
    if not start_hub():
        out["msg"] = "서버가 안 켜졌어요. 잠시 뒤 다시 눌러 주세요."
        return out
    if not link_pc():
        out["msg"] = "PC 비서를 서버에 붙이지 못했어요. 다시 눌러 주세요."
        return out
    progress("Tailscale 로 휴대폰 주소를 여는 중… 브라우저에 Tailscale 동의 화면이 뜨면 허용(Enable)을 눌러 주세요.")
    ok, _opened = serve(exe)
    if not ok:
        out["msg"] = ("휴대폰 주소를 아직 못 열었어요. 브라우저의 Tailscale 화면에서 HTTPS 허용을 누른 뒤 "
                      "다시 눌러 주세요.")
        return out
    out.update(ok=True, url=url, code=phone_code(),
               msg=f"켜졌어요. 아이폰 Tailscale 앱이 켜진 상태에서 사파리로 {url} 에 들어가 아래 6자리를 넣어 주세요.")
    return out


def autostart() -> None:
    """비서가 켜질 때: 설정에서 켜 둔 경우에만 서버를 뒤에서 켬 (창이 멈추지 않게 따로)."""
    try:
        from config import load_settings
        if not load_settings().get("phone_local"):
            return
    except Exception:  # noqa: BLE001
        return

    def work():
        try:
            if start_hub():
                link_pc()
        except Exception:  # noqa: BLE001
            log.exception("휴대폰용 서버 켜기 실패 (비서는 그대로 씀)")
    threading.Thread(target=work, daemon=True).start()
