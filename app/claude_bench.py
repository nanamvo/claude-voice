"""Claude Pro(이 PC 의 Claude Code) 속도와 구글 연결 확인용. 지훈님 PC 에서 한 번 돌려 보는 도구.

python claude_bench.py  -> 결과를 화면과 logs/claude_bench.txt 에 적음.
일정·메일 내용은 적지 않고 '몇 개' 와 걸린 시간만 적음.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time

import fallback_ai as fb

BASE = ["--tools", "", "--setting-sources", "", "--no-session-persistence", "--effort", "low"]
lines: list[str] = []


def say(s: str) -> None:
    print(s, flush=True)
    lines.append(s)


def run(args: list[str], stdin: str = "", timeout: float = 90.0) -> tuple[float, str, str]:
    t0 = time.time()
    kw = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE,
              cwd=str(fb._cli_workdir()), env=fb._cli_env())
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000
    try:
        p = subprocess.run(args, input=stdin.encode("utf-8"), timeout=timeout, **kw)  # noqa: S603
        return time.time() - t0, p.stdout.decode("utf-8", "ignore"), p.stderr.decode("utf-8", "ignore")
    except subprocess.TimeoutExpired:
        return time.time() - t0, "", "timeout"


def result_of(out: str) -> str:
    for ln in reversed(out.strip().splitlines()):
        try:
            o = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(o, dict) and "result" in o:
            return ("오류: " if o.get("is_error") else "") + str(o.get("result"))[:60]
    return "(대답 없음)"


def warm(exe: str, model: str, turns: int = 3) -> None:
    """미리 켜 둔 프로세스에 말만 넣었을 때 걸리는 시간 (실제 비서가 쓰는 방식)."""
    st = {"claude_pro_path": exe, "claude_pro_web_search": False}
    p = fb.Provider("claude_pro", "Claude Pro", "", "", model, "cli")
    for i in range(turns):
        fb.prewarm(p, "숫자 하나만 답해.", st, stream=False, web=False)
        time.sleep(6)                       # 미리 켜 둘 시간
        t1 = time.time()
        try:
            ans = fb.cli_complete(p, "숫자 하나만 답해.", f"{i + 2} 더하기 {i + 3}은?", st, timeout=40, web=False)
            say(f"  [{model} 미리 켜 둠] {i + 1}번째 {time.time() - t1:.2f}초 -> {ans[:20]!r}")
        except Exception as e:  # noqa: BLE001
            say(f"  [{model} 미리 켜 둠] {i + 1}번째 실패 {time.time() - t1:.2f}초: {e}")
    fb.SPARES.close()


def intent(exe: str) -> None:
    """실제 '할 일 고르기' 한 번 (유튜브 앱 창 문장)."""
    import intent_ai
    st = {"claude_pro_path": exe, "intent_brain": "claude"}
    intent_ai.prewarm(st)
    time.sleep(6)
    t1 = time.time()
    try:
        p = intent_ai._claude_provider(st)
        user = intent_ai._user_msg("창 말고 유튜브 앱", [], [], "", ["유튜브 (chrome 웹앱 창)", "카카오톡"], [], "")
        got = intent_ai._call_claude(p, user, 40, st)
        say(f"  [할 일 고르기 haiku] {time.time() - t1:.2f}초 -> {got}")
    except Exception as e:  # noqa: BLE001
        say(f"  [할 일 고르기 haiku] 실패 {time.time() - t1:.2f}초: {e}")
    fb.SPARES.close()


def main() -> None:
    exe = fb.claude_code_path({})
    say(f"Claude Code: {exe}")
    if not exe:
        return
    el, out, err = run([exe, "--version"], timeout=30)
    say(f"버전: {out.strip()} ({el:.1f}초)")
    for model in ("haiku", "sonnet"):
        for i in range(2):
            el, out, err = run([exe, "-p", "--model", model, *BASE, "--strict-mcp-config",
                                "--output-format", "json"], "3 더하기 4는? 숫자만.")
            # 매번 새로 켜는 방식 (예전 방식)
            say(f"  [{model} 매번 새로 켜기] {el:.2f}초 -> {result_of(out)} {err.strip()[:80]}")
    for model in ("haiku", "sonnet"):
        warm(exe, model)
    intent(exe)
    el, out, err = run([exe, "mcp", "list"], timeout=90)
    names = [ln.strip()[:90] for ln in (out + err).splitlines()
             if any(k in ln.lower() for k in ("google", "gmail", "calendar", "drive", "claude.ai"))]
    say(f"연결된 도구 ({el:.1f}초):")
    for n in names[:20]:
        say("  " + n)
    import shared_context as sc
    from config import load_settings
    t1 = time.time()
    td = sc.discover(load_settings())
    say(f"구글 읽기 도구 찾기 {time.time() - t1:.1f}초: 전체 {td.get('all_count')}개 중 읽기 {len(td.get('read') or [])}개")
    for n in (td.get("read") or [])[:20]:
        say("  읽기 허용: " + n)
    for m in (td.get("servers") or [])[:10]:
        say(f"  연결: {m}")
    for tr in td.get("tries") or []:
        say(f"  시도 {tr}")
    t1 = time.time()
    ok, msg = sc.refresh(load_settings())
    d = sc.load()
    say(f"공용 메모·일정·메일 읽기: {time.time() - t1:.1f}초 -> {'성공' if ok else '실패'} {msg} "
        f"(메모 {len(d.get('memo') or '')}자, 못 읽음 {d.get('errors')})")
    try:
        from config import data_dir
        f = data_dir() / "logs" / "claude_bench.txt"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("\n".join(lines), encoding="utf-8")
        say(f"저장: {f}")
    except Exception as e:  # noqa: BLE001
        say(f"저장 실패: {e}")


if __name__ == "__main__":
    main()
