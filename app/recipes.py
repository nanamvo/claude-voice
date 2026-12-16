"""한 번 해 본 화면 조작 기억하기.

화면 조작이 끝까지 잘 되면 그 순서(어느 창의 어디를 눌렀는지, 무슨 키를 눌렀는지)를 저장해 두고,
같은 말이나 비슷한 말을 다시 하면 AI 없이 바로 다시 합니다. 다시 해 봤는데 안 되면 화면을 보고 고쳐서
기억도 고칩니다. "그거 잊어" 로 지울 수 있습니다.

글자를 입력하는 순서(메시지 내용 등)가 들어 있으면, 말이 똑같을 때만 다시 씁니다.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime

import actions
import screen_control as sc
from config import data_dir
from text_utils import normalize, similarity

log = logging.getLogger("recipes")
MATCH = 0.85


def _path():
    return data_dir() / "recipes.json"


def load() -> list[dict]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(items: list[dict]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _key(text: str) -> str:
    return normalize(text).replace(" ", "")


def has_typing(r: dict) -> bool:
    return any(s.get("type") == "type" for s in r.get("steps", []))


def match(text: str) -> dict | None:
    k = _key(text)
    if not k:
        return None
    best, score = None, 0.0
    for r in load():
        sc_ = max([similarity(k, _key(p)) for p in [r["phrase"]] + r.get("phrases", [])] or [0])
        need = 0.999 if has_typing(r) else MATCH
        if sc_ >= need and sc_ > score:
            best, score = r, sc_
    return best


def remember(phrase: str, steps: list[dict], goal: str | None = None) -> dict | None:
    """성공한 순서 저장 (같은 말이면 덮어씀). 쓸모없는 순서는 저장 안 함."""
    steps = [s for s in steps if s.get("type") not in ("done", "ask_user", "hand_over")]
    if not steps:
        return None
    items = load()
    k = _key(phrase)
    items = [r for r in items if _key(r["phrase"]) != k]
    r = {"phrase": phrase.strip(), "goal": goal or phrase.strip(), "steps": steps,
         "saved": datetime.now().isoformat(timespec="seconds"), "used": 0, "fixed": 0}
    items.append(r)
    _save(items[-200:])
    return r


def update(r: dict, steps: list[dict]) -> None:
    items = load()
    for it in items:
        if _key(it["phrase"]) == _key(r["phrase"]):
            it["steps"] = steps
            it["fixed"] = it.get("fixed", 0) + 1
            it["saved"] = datetime.now().isoformat(timespec="seconds")
    _save(items)


def mark_used(r: dict) -> None:
    items = load()
    for it in items:
        if _key(it["phrase"]) == _key(r["phrase"]):
            it["used"] = it.get("used", 0) + 1
            it["last_used"] = datetime.now().isoformat(timespec="seconds")
    _save(items)


def last() -> dict | None:
    items = load()
    if not items:
        return None
    return max(items, key=lambda r: max(r.get("last_used", ""), r.get("saved", "")))


def forget(phrase: str | None = None) -> dict | None:
    """phrase 가 없으면 가장 최근 것. 지운 것을 돌려줌."""
    items = load()
    if not items:
        return None
    if phrase:
        k = _key(phrase)
        scored = [(max(similarity(k, _key(p)) for p in [r["phrase"]] + r.get("phrases", [])), r) for r in items]
        score, target = max(scored, key=lambda t: t[0])
        if score < 0.7 and not any(k and k in _key(r["phrase"]) for r in items):
            return None
        if score < 0.7:
            target = next(r for r in items if k in _key(r["phrase"]))
    else:
        target = last()
    _save([r for r in items if _key(r["phrase"]) != _key(target["phrase"])])
    return target


def forget_all() -> int:
    n = len(load())
    _save([])
    return n


# ---------------------------------------------------------------- 다시 하기
def replay(r: dict, confirm, stop=None, on_step=None) -> tuple[bool, list[dict], str]:
    """기억한 순서대로 바로 실행. (끝까지 했는지, 한 동작들, 못 한 이유)

    되돌리기 어려운 동작(보내기·예약·삭제 등)은 기억해 둔 것이라도 다시 말로 확인받습니다.
    """
    done: list[dict] = []
    dry = os.environ.get("CLAUDE_VOICE_DRYRUN") == "1"
    steps = r.get("steps", [])
    for n, s in enumerate(steps, 1):
        if stop is not None and stop.is_set():
            return False, done, "멈췄어요"
        if on_step:
            try:
                on_step(n, len(steps), s.get("label") or s.get("type") or "")
            except Exception:  # noqa: BLE001
                pass
        risk = s.get("risk", "none")
        if risk in ("payment", "password", "terms", "captcha"):
            return False, done, "직접 하실 단계"
        if risk != "none":
            what = s.get("label") or s.get("type")
            if not confirm(f"기억해 둔 순서에 '{what}' 단계가 있어요. 진행할까요?"):
                return False, done, "확인 안 받음"
        typ = s["type"]
        if typ in ("click", "double_click", "right_click"):
            fg = sc.foreground()
            if s.get("process") and fg.get("process", "").lower() != s["process"].lower():
                fg = sc.focus_process(s["process"]) or {}
                if fg.get("process", "").lower() != s["process"].lower():
                    return False, done, f"{s['process']} 창을 못 찾았어요"
            l, t, rr, b = fg.get("rect") or (0, 0, 0, 0)
            if "rx" in s and rr > l and b > t:
                x, y = int(l + s["rx"] * (rr - l)), int(t + s["ry"] * (b - t))
            else:
                x, y = s.get("ax", 0), s.get("ay", 0)
            sc.click(x, y, "right" if typ == "right_click" else "left", double=typ == "double_click")
        elif typ == "type":
            actions.type_text(s.get("text", ""))
        elif typ == "key":
            if s.get("keys"):
                actions.hotkey(*s["keys"])
        elif typ == "scroll":
            sc.scroll(s.get("ax", 0), s.get("ay", 0), s.get("direction", "down"), s.get("amount", 5))
        elif typ == "open_url":
            actions.open_url(s["url"])
        elif typ == "open_app":
            actions.launch(s.get("target") or s.get("app", ""))
        elif typ == "wait":
            if not dry:
                time.sleep(float(s.get("seconds", 1.5)))
        done.append(s)
        if not dry:
            time.sleep(1.5 if typ in ("open_url", "open_app") else 0.5)
    return True, done, ""
