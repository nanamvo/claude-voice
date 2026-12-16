#!/usr/bin/env python3
"""Oracle 무료 서버(Ubuntu)에 클로드 서버를 '우리가 서명한 버전'만 깔고 켭니다.

처음 만들 때(cloud-init)와 하루 한 번 업데이트(systemd 타이머)에 같이 씁니다.
- 공개 저장소의 manifest.json 서명(ed25519)을 확인하고, zip 의 sha256·크기까지 맞을 때만 씀.
- 새 버전이 안 켜지면 바로 전 버전으로 되돌림.
- 접속 열쇠·API 키는 여기서 만들거나 읽지 않음 (서버가 /opt/claude/data 안에서 스스로 관리).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

MANIFEST_URL = "https://raw.githubusercontent.com/nanamvo/claude-voice/updates/manifest.json"
ZIP_PREFIX = "https://raw.githubusercontent.com/nanamvo/claude-voice/updates/"
PUBLIC_KEY = "wQsn/2CEx85hoxILgHjqnu8xgf1kE4M3grSRjdMhUhU="
ROOT = Path(os.environ.get("CLAUDE_ROOT", "/opt/claude"))
KEEP = 2                     # 남겨 둘 버전 수 (지금 것 + 하나 전)
APP_UID = 1000               # 서버 컨테이너 안 'claude' 사용자


def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def get(url: str, limit: int, timeout: float = 60.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "claude-server-installer"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("too large")
    return data


def vtuple(v: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return (0,)


def signed_payload(manifest: dict) -> bytes:
    body = {k: v for k, v in manifest.items() if k != "sig"}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def verify(manifest: dict, pub: str = PUBLIC_KEY) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(pub)).verify(
            base64.b64decode(manifest["sig"]), signed_payload(manifest))
        return True
    except (InvalidSignature, KeyError, ValueError, TypeError):
        return False


def extract(data: bytes, dest: Path) -> None:
    """zip 안의 app/ 와 installer/server/ 만 꺼내 dest/app, dest/server 로 (바깥 경로는 거절)."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    root = dest.resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("app/"):
                rel = name
            elif name.startswith("installer/server/"):
                rel = "server/" + name[len("installer/server/"):]
            else:
                continue
            if info.is_dir() or not rel.strip("/"):
                continue
            out = (dest / rel).resolve()
            if root not in out.parents:
                raise ValueError("bad path in zip")
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f)
    if not (dest / "server" / "hub.py").exists() or not (dest / "server" / "vm" / "docker-compose.yml").exists():
        raise ValueError("server files missing")


def site() -> str:
    """https 주소 이름: 공인 IP 를 sslip.io 이름으로 (예: 1.2.3.4 → 1-2-3-4.sslip.io). 한 번 정하면 파일에 둠."""
    f = ROOT / "site.txt"
    if f.exists() and f.read_text().strip():
        return f.read_text().strip()
    ip = get("https://checkip.amazonaws.com", 64, 20).decode().strip()
    parts = ip.split(".")
    if len(parts) != 4 or not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
        raise ValueError("public ip not found")
    name = "-".join(parts) + ".sslip.io"
    f.write_text(name + "\n")
    return name


def compose(rel: Path, *args: str) -> int:
    env = dict(os.environ, SITE=site(), CLAUDE_DATA=str(ROOT / "data"))
    cmd = ["docker", "compose", "-p", "claude", "-f", str(rel / "server" / "vm" / "docker-compose.yml"), *args]
    log("run: " + " ".join(cmd[:6]) + " ...")
    return subprocess.call(cmd, env=env)


def healthy(wait: float = 240) -> bool:
    """서버가 안에서 켜졌는지 (컨테이너 안 /healthz)."""
    end = time.time() + wait
    while time.time() < end:
        rc = subprocess.call(["docker", "exec", "claude-claude-1", "python", "-c",
                              "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8787/healthz',timeout=5)"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if rc == 0:
            return True
        time.sleep(10)
    return False


def switch(rel: Path) -> None:
    tmp = ROOT / "current.new"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(rel)
    os.replace(tmp, ROOT / "current")


def prune() -> None:
    rels = sorted((p for p in (ROOT / "rel").iterdir() if p.is_dir()), key=lambda p: vtuple(p.name), reverse=True)
    cur = (ROOT / "current").resolve() if (ROOT / "current").exists() else None
    for p in rels[KEEP:]:
        if p.resolve() != cur:
            shutil.rmtree(p, ignore_errors=True)


def main(argv: list[str]) -> int:
    ROOT.mkdir(parents=True, exist_ok=True)
    data = ROOT / "data"
    data.mkdir(exist_ok=True)
    if hasattr(os, "geteuid") and os.geteuid() == 0:     # 서버 컨테이너가 쓸 수 있게
        for p in (data, *data.iterdir()):
            os.chown(p, APP_UID, APP_UID)

    m = json.loads(get(MANIFEST_URL, 64 * 1024))
    if not verify(m):
        log("manifest 서명이 맞지 않아 아무것도 바꾸지 않아요.")
        return 1
    ver = str(m.get("version", ""))
    cur_file = ROOT / "version.txt"
    cur = cur_file.read_text().strip() if cur_file.exists() else ""
    if cur and vtuple(ver) <= vtuple(cur) and "--force" not in argv:
        log(f"이미 최신이에요 ({cur}).")
        return 0
    url = str(m.get("zip_url", ""))
    if not url.startswith(ZIP_PREFIX) or ".." in url:
        log("zip 주소가 우리 저장소가 아니에요.")
        return 1
    blob = get(url, 64 * 1024 * 1024, 300)
    if len(blob) != int(m.get("size", -1)) or hashlib.sha256(blob).hexdigest() != m.get("sha256"):
        log("zip 지문이 맞지 않아요.")
        return 1
    rel = ROOT / "rel" / ver
    extract(blob, rel)
    prev = (ROOT / "current").resolve() if (ROOT / "current").exists() else None

    if compose(rel, "up", "-d", "--build", "--remove-orphans") == 0 and healthy():
        switch(rel)
        cur_file.write_text(ver + "\n")
        prune()
        subprocess.call(["docker", "image", "prune", "-f"], stdout=subprocess.DEVNULL)
        log(f"클로드 서버 {ver} 켜졌어요: https://{site()}")
        return 0
    log(f"{ver} 이 안 켜져서 되돌려요.")
    if prev and prev.exists():
        compose(prev, "up", "-d", "--build", "--remove-orphans")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
