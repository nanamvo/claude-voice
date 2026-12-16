"""Oracle 무료 서버를 버튼 두 번으로: '준비 글 복사' → Oracle 화면에 붙여 넣기 → 'Oracle 서버 연결'.

- 준비 글(cloud-init)에는 비밀번호·API 키가 없고, 한 번용 연결 번호도 해시만 들어감.
  번호 자체는 이 PC 의 .env(CLAUDE_ORACLE_SETUP)에만 두고, 화면·로그에 적지 않음.
- 연결: 공인 IP → https://1-2-3-4.sslip.io 가 켜질 때까지 기다렸다가 그 번호로 붙고, 번호는 지움.
"""
from __future__ import annotations

import hashlib
import ipaddress
import logging
import secrets
import string
import time
import urllib.request
from pathlib import Path

log = logging.getLogger("oracle_setup")
ENV_NAME = "CLAUDE_ORACLE_SETUP"
LIMIT = 32000          # Oracle 'cloud-init 스크립트' 칸이 받는 크기보다 작게


def _vm_dir() -> Path:
    here = Path(__file__).resolve().parent.parent
    for p in (here / "installer" / "server" / "vm", here / "server" / "vm"):
        if (p / "oracle_cloud_init.sh.tmpl").exists():
            return p
    raise FileNotFoundError("oracle files")


def code_hash(code: str) -> str:
    """서버(hub.code_hash)와 같은 방식."""
    return hashlib.sha256(("claude-pair:" + code).encode()).hexdigest()


def new_code() -> str:
    abc = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(abc) for _ in range(32))


def make_script(save_code=None) -> str:
    """Oracle 에 붙여 넣을 글. 새 한 번용 번호를 만들어 .env 에만 저장."""
    d = _vm_dir()
    code = new_code()
    tmpl = (d / "oracle_cloud_init.sh.tmpl").read_text(encoding="utf-8")
    inst = (d / "oracle_install.py").read_text(encoding="utf-8")
    text = tmpl.replace("__CODEHASH__", code_hash(code)).replace("__INSTALLER__", inst.rstrip("\n"))
    text = text.replace("\r\n", "\n")
    if len(text.encode("utf-8")) > LIMIT:
        raise ValueError("script too large")
    if save_code is None:
        import fallback_ai
        save_code = lambda c: fallback_ai.save_env_key(ENV_NAME, c)  # noqa: E731
    save_code(code)
    log.info("Oracle 준비 글을 만들었어요 (번호는 기록하지 않음).")
    return text


def site_url(ip: str) -> str:
    """공인 IPv4 → https://1-2-3-4.sslip.io. 잘못된 값이면 ''."""
    ip = (ip or "").strip()
    try:
        a = ipaddress.IPv4Address(ip)
    except ValueError:
        return ""
    if a.is_private or a.is_loopback or a.is_unspecified or a.is_multicast or a.is_reserved or a.is_link_local:
        return ""
    return "https://" + str(a).replace(".", "-") + ".sslip.io"


def _up(url: str, timeout: float = 8) -> bool:
    try:
        with urllib.request.urlopen(url + "/healthz", timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def connect(ip: str, progress=lambda msg: None, wait: float = 1800, step: float = 20,
            get_code=None, clear_code=None, up=_up, pair=None) -> tuple[bool, str]:
    """서버가 켜질 때까지 기다렸다가 한 번용 번호로 연결. (성공 여부, 보여 줄 말)."""
    url = site_url(ip)
    if not url:
        return False, "공인 IP 를 다시 확인해 주세요 (예: 152.70.1.2)."
    if get_code is None:
        import fallback_ai
        get_code = lambda: fallback_ai.api_key(ENV_NAME)  # noqa: E731
        clear_code = clear_code or (lambda: fallback_ai.save_env_key(ENV_NAME, ""))
    code = get_code()
    if not code:
        return False, "이 PC 에서 만든 준비 글이 없어요. '준비 글 복사'부터 다시 해 주세요."
    end = time.time() + wait
    n = 0
    while not up(url):
        n += 1
        if time.time() >= end:
            return False, ("서버가 아직 안 켜졌어요. Oracle 화면에서 서버가 '실행 중'인지, "
                           "80·443 길을 열었는지 확인하고 다시 눌러 주세요.")
        progress(f"서버가 켜지길 기다리는 중… ({n * int(step) // 60}분 지남, 보통 10분쯤 걸려요)")
        time.sleep(step)
    progress("서버가 켜졌어요. 연결하는 중…")
    if pair is None:
        import pair_pc
        pair = pair_pc.connect
    ok, msg = pair(url, code)
    if ok and clear_code:
        clear_code()
    return ok, msg
