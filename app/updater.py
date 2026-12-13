"""자동 업데이트 (한 번 설치하면 새 버전을 알아서 받아 적용).

안전 장치
- 업데이트 목록(manifest)은 우리가 만든 비밀 열쇠로 서명돼 있어야 하고, 앱 안에 든 공개 열쇠로 확인합니다.
  서명이 맞지 않으면 아무것도 받지 않습니다.
- 받은 압축 파일은 목록에 적힌 SHA-256 값과 똑같아야 합니다.
- 압축은 따로 마련한 대기 폴더에만 풀고, 실제 교체는 프로그램이 쉬는 동안 launcher.py 가 합니다.
- 새 버전이 켜지자마자 죽으면 launcher.py 가 이전 버전으로 되돌립니다.
- 남의 코드를 인터넷에서 바로 받아 실행하지 않습니다. 우리가 검토하고 서명한 버전만 받습니다.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

log = logging.getLogger("updater")

PROG_DIR = Path(__file__).resolve().parent.parent          # ...\ClaudeVoice\program
BASE_DIR = PROG_DIR.parent                                   # ...\ClaudeVoice
STAGE_DIR = BASE_DIR / "update_staged"                       # 받아서 풀어 둔 새 버전
READY_FLAG = BASE_DIR / "update_ready.json"                  # launcher 에게 "바꿔도 돼" 표시
BLOCKED_FLAG = BASE_DIR / "update_blocked.json"              # launcher 가 바꿔 끼우지 못했을 때
MAX_ZIP = 60 * 1024 * 1024
REQUIRED = ("app/main.py", "app/assistant.py", "VERSION", "requirements.txt")
EXIT_UPDATE = 3      # 프로그램이 이 번호로 끝나면 launcher 가 교체 후 다시 켬
EXIT_RESTART = 4     # 그냥 다시 켜기 (설정 바꿈)


def current_version() -> str:
    try:
        return (PROG_DIR / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0"


def vtuple(v: str) -> tuple[int, ...]:
    out = []
    for part in str(v).replace("-", ".").split("."):
        try:
            out.append(int(part))
        except ValueError:
            out.append(0)
    return tuple(out)


def update_config() -> dict:
    try:
        return json.loads((PROG_DIR / "config" / "update.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def signed_payload(manifest: dict) -> bytes:
    """서명 대상: sig 를 뺀 나머지를 키 순서대로 정리한 JSON."""
    body = {k: v for k, v in manifest.items() if k != "sig"}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def verify_manifest(manifest: dict, public_key_b64: str) -> bool:
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        log.warning("cryptography 가 없어 업데이트를 확인할 수 없어요")
        return False
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        key.verify(base64.b64decode(manifest["sig"]), signed_payload(manifest))
        return True
    except (InvalidSignature, KeyError, ValueError, TypeError):
        return False


def _get(url: str, limit: int, timeout: float = 30.0) -> bytes:
    if not url.startswith("https://"):
        raise ValueError("https 주소만 받아요")
    req = urllib.request.Request(url, headers={"User-Agent": "ClaudeVoice-Updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("파일이 너무 커요")
    return data


def safe_extract(data: bytes, dest: Path) -> None:
    """압축 안의 경로가 대기 폴더 밖으로 나가지 못하게 확인하며 풉니다."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    root = dest.resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        # 맨 위 폴더 하나로 감싸여 있으면 벗김 (클로드_음성비서/...)
        tops = {n.split("/", 1)[0] for n in names if n.strip("/")}
        strip = (tops.pop() + "/") if len(tops) == 1 and all("/" in n for n in names if n.strip("/")) else ""
        for info in z.infolist():
            name = info.filename[len(strip):] if strip and info.filename.startswith(strip) else info.filename
            if not name or name.endswith("/"):
                continue
            target = (dest / name).resolve()
            if root not in target.parents:
                raise ValueError(f"이상한 경로: {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    for need in REQUIRED:
        if not (dest / need).exists():
            raise ValueError(f"필요한 파일이 없어요: {need}")


def check_and_stage(cfg: dict | None = None, now_version: str | None = None) -> str | None:
    """새 버전이 있으면 받아서 대기 폴더에 풀고 버전 문자열을 돌려줌. 없거나 실패하면 None."""
    cfg = cfg if cfg is not None else update_config()
    url, pub = cfg.get("manifest_url", ""), cfg.get("public_key", "")
    if not url or not pub:
        return None
    manifest = json.loads(_get(url, 64 * 1024, timeout=15).decode("utf-8"))
    if not verify_manifest(manifest, pub):
        log.warning("업데이트 목록 서명이 맞지 않아 무시해요")
        return None
    new = str(manifest.get("version", ""))
    if vtuple(new) <= vtuple(now_version or current_version()):
        return None
    if READY_FLAG.exists():
        try:
            if json.loads(READY_FLAG.read_text(encoding="utf-8")).get("version") == new:
                return new  # 이미 받아 둠
        except (OSError, json.JSONDecodeError):
            pass
    data = _get(manifest["zip_url"], MAX_ZIP)
    if hashlib.sha256(data).hexdigest() != manifest.get("sha256", "").lower():
        log.warning("받은 파일의 확인값이 달라 버려요")
        return None
    safe_extract(data, STAGE_DIR)
    if (STAGE_DIR / "VERSION").read_text(encoding="utf-8").strip() != new:
        log.warning("압축 안 버전이 목록과 달라 버려요")
        shutil.rmtree(STAGE_DIR, ignore_errors=True)
        return None
    READY_FLAG.write_text(json.dumps({"version": new, "notes": manifest.get("notes", ""),
                                      "staged_at": time.time()}, ensure_ascii=False), encoding="utf-8")
    log.info("새 버전 %s 을 받아 뒀어요", new)
    return new


CONTROL_PORT = 47391   # main.py 가 듣는 번호


def start_launcher() -> None:
    """launcher.py 를 새로 켬 (받아 둔 새 버전이 있으면 켜면서 바꿔 끼움)."""
    py = sys.executable
    if os.name == "nt" and py.lower().endswith("python.exe"):
        w = Path(py).with_name("pythonw.exe")
        py = str(w) if w.exists() else py
    kw = {"cwd": str(PROG_DIR), "close_fds": True}
    if os.name == "nt":
        # 따로 떨어져서, 창 없이, 이 프로그램이 묶인 작업 그룹에서도 빠져나와 (같이 꺼지지 않게)
        kw["creationflags"] = 0x01000000 | 0x00000008 | 0x00000200
        try:
            subprocess.Popen([py, str(PROG_DIR / "launcher.py")], **kw)  # noqa: S603
            return
        except OSError:
            kw["creationflags"] = 0x00000008 | 0x00000200   # 빠져나오기가 막혀 있으면 그냥 따로
    subprocess.Popen([py, str(PROG_DIR / "launcher.py")], **kw)  # noqa: S603


def apply_staged_now() -> bool:
    """받아 둔 새 버전을 지금 적용. 비서가 켜져 있으면 비서에게 알리고(비서가 꺼지면 launcher 가 바꿈),
    꺼져 있으면 launcher 를 켬. 비서에게 알렸으면 True."""
    try:
        with socket.create_connection(("127.0.0.1", CONTROL_PORT), timeout=1) as c:
            c.sendall(b"update")
        return True
    except OSError:
        start_launcher()
        return False


def check_now() -> tuple[str, str]:
    """설정 창 '업데이트 확인' 버튼용. ("none"|"latest"|"ready"|"error", 설명)"""
    cfg = update_config()
    if not cfg.get("manifest_url"):
        return "none", ""
    try:
        v = check_and_stage(cfg)
    except Exception as e:  # noqa: BLE001
        log.info("업데이트 확인 실패: %s", e)
        return "error", str(e)[:120]
    if v:
        return "ready", v
    if ready_version():
        return "ready", ready_version() or ""
    return "latest", current_version()


def blocked_version() -> str | None:
    """launcher 가 바꿔 끼우다 실패한 버전 (없으면 None)."""
    try:
        return json.loads(BLOCKED_FLAG.read_text(encoding="utf-8")).get("version")
    except (OSError, json.JSONDecodeError, AttributeError):
        return None


def ready_version() -> str | None:
    try:
        return json.loads(READY_FLAG.read_text(encoding="utf-8")).get("version")
    except (OSError, json.JSONDecodeError):
        return None


class AutoUpdater:
    """백그라운드에서 몇 시간마다 확인. 받은 게 있으면 on_ready(version) 호출."""

    def __init__(self, settings: dict, on_ready, first_delay: float = 120.0):
        self.settings = settings
        self.on_ready = on_ready
        self.first_delay = first_delay
        self._stop = threading.Event()

    def start(self) -> None:
        if not self.settings.get("auto_update", True):
            return
        if os.environ.get("CLAUDE_VOICE_LAUNCHER") != "1":
            log.info("launcher 없이 켜져서 자동 업데이트는 쉬어요")
            return
        threading.Thread(target=self._run, daemon=True, name="updater").start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        if self._stop.wait(self.first_delay):
            return
        hours = max(0.25, float(self.settings.get("update_check_hours", 0.5)))   # 작은 manifest 만 확인 (30분마다)
        while not self._stop.is_set():
            try:
                v = check_and_stage()
                if v:
                    self.on_ready(v)
            except Exception as e:  # noqa: BLE001
                log.info("업데이트 확인 실패 (다음에 다시): %s", e)
            if self._stop.wait(hours * 3600):
                return
