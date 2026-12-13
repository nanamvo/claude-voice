"""배운 명령 저장/실행.

배운 명령은 '프로그램 코드'가 아니라 정해진 동작(웹 열기, 앱 켜기, 단축키 등)의
목록이라서, 인터넷에서 받은 코드를 몰래 실행하는 일이 생기지 않습니다.
파일: %APPDATA%\\ClaudeVoice\\learned_commands.json (직접 고쳐도 됩니다)
"""
from __future__ import annotations

import logging
import time
from datetime import datetime

import actions
from config import load_json, save_json

log = logging.getLogger("learned")
FILE = "learned_commands.json"


def load() -> list[dict]:
    data = load_json(FILE, [])
    return data if isinstance(data, list) else []


def add(cmd: dict) -> None:
    items = [c for c in load() if c.get("name") != cmd.get("name")]
    items.append({"name": cmd["name"], "triggers": cmd["triggers"], "actions": cmd["actions"],
                  "created": datetime.now().isoformat(timespec="seconds")})
    save_json(FILE, items)


def remove(name: str) -> bool:
    items = load()
    kept = [c for c in items if c.get("name") != name]
    save_json(FILE, kept)
    return len(kept) != len(items)


def run(cmd: dict, apps: list[dict], speak) -> list[str]:
    """명령 실행. 실패한 동작 설명 목록을 돌려줍니다."""
    problems = []
    for act in cmd.get("actions", []):
        typ, val = act.get("type"), str(act.get("value", ""))
        try:
            if typ == "open_url":
                if not val.startswith(("http://", "https://")):
                    raise ValueError("웹 주소가 아님")
                actions.open_url(val)
            elif typ == "open_app":
                found = actions.find_app(val, apps)
                if found:
                    actions.launch(found[1])
                elif val.lower().endswith(".exe"):
                    actions.launch(val)
                else:
                    problems.append(f"{val}을 찾지 못했어요")
            elif typ == "open_path":
                actions.open_path(val)
            elif typ == "hotkey":
                actions.hotkey(*[k.strip() for k in val.split("+") if k.strip()])
            elif typ == "type_text":
                actions.type_text(val)
            elif typ == "media":
                actions.media(val)
            elif typ == "volume":
                if val.startswith("set:"):
                    actions.volume("set", int(val[4:]))
                else:
                    actions.volume(val)
            elif typ == "say":
                speak(val)
            elif typ == "wait":
                time.sleep(min(30.0, float(val or 1)))
            elif typ == "youtube":
                actions.youtube(val or None)
            elif typ == "search":
                actions.web_search(val)
            else:
                problems.append(f"모르는 동작 {typ}")
            time.sleep(0.3)
        except Exception as e:
            log.exception("동작 실패: %s", act)
            problems.append(f"{typ} 실패 ({e})")
    return problems


def describe(cmd: dict) -> str:
    return f"'{cmd['triggers'][0]}'" if cmd.get("triggers") else cmd.get("name", "")
