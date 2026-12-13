"""CurseForge(마인크래프트 모드팩) 인스턴스 찾기.

CurseForge 공식 안내(Getting Started)에 나온 기본 모드 폴더:
  Windows  C:\\Users\\<사용자>\\curseforge\\minecraft\\
그 안의 Instances\\<인스턴스 이름>\\minecraftinstance.json 이 인스턴스 하나입니다.
설치할 때 다른 위치를 골랐을 수 있어서 문서 폴더, 각 드라이브 바로 아래도 찾아보고,
설정의 "curseforge_instances_dir" 로 직접 정할 수도 있습니다.

인스턴스를 바로 실행하는 명령줄·주소는 CurseForge 공식 자료에서 찾지 못해서
(2026-12-13 확인), 지금은 CurseForge 를 열고 사용자가 Play 를 누르도록 안내합니다.
파일은 이름(name) 한 줄만 읽습니다.
"""
from __future__ import annotations

import json
import logging
import os
import string
import sys
from pathlib import Path

log = logging.getLogger("curseforge")
IS_WIN = sys.platform == "win32"
PREFIX = "curseforge-instance:"
INSTANCE_FILE = "minecraftinstance.json"


def candidate_dirs(custom: str | None = None) -> list[Path]:
    out: list[Path] = []

    def add(p):
        try:
            p = Path(os.path.expandvars(str(p)))
        except Exception:  # noqa: BLE001
            return
        if p not in out:
            out.append(p)

    if custom:
        add(custom)
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    add(home / "curseforge" / "minecraft" / "Instances")            # 공식 기본 위치 (Windows)
    add(home / "Documents" / "curseforge" / "minecraft" / "Instances")  # 공식 기본 위치 (Mac/Linux 쪽 모양)
    od = os.environ.get("OneDrive")
    if od:
        add(Path(od) / "Documents" / "curseforge" / "minecraft" / "Instances")
        add(Path(od) / "문서" / "curseforge" / "minecraft" / "Instances")
    if IS_WIN:
        for d in string.ascii_uppercase:
            root = Path(f"{d}:\\")
            add(root / "curseforge" / "minecraft" / "Instances")
            add(root / "CurseForge" / "minecraft" / "Instances")
    return out


def read_name(folder: Path) -> str:
    """minecraftinstance.json 의 name, 없으면 폴더 이름."""
    try:
        with open(folder / INSTANCE_FILE, encoding="utf-8-sig") as fh:
            data = json.load(fh)
        name = data.get("name") if isinstance(data, dict) else None
        if isinstance(name, str) and name.strip():
            return name.strip()
    except (OSError, ValueError):
        pass
    return folder.name


def scan(custom: str | None = None) -> list[tuple[str, Path]]:
    """[(인스턴스 이름, 폴더)]"""
    found: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for base in candidate_dirs(custom):
        try:
            if not base.is_dir():
                continue
            subs = sorted(p for p in base.iterdir() if p.is_dir())
        except OSError:
            continue
        for sub in subs:
            if not (sub / INSTANCE_FILE).is_file():
                continue
            key = str(sub.resolve()).lower()
            if key in seen:
                continue
            seen.add(key)
            found.append((read_name(sub), sub))
    if found:
        log.info("CurseForge 인스턴스 %d개 찾음", len(found))
    return found


def target_for(folder: Path) -> str:
    return PREFIX + str(folder)


def is_instance_target(target: str) -> bool:
    return str(target or "").startswith(PREFIX)
