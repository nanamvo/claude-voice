"""자동 업데이트(서명·확인값·교체·되돌리기)와 다른 AI 로 넘어가기를 확인합니다."""
import base64
import hashlib
import io
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("CLAUDE_VOICE_DATA", tempfile.mkdtemp())
os.environ.setdefault("CLAUDE_VOICE_MODELS", tempfile.mkdtemp())
os.environ["CLAUDE_VOICE_DRYRUN"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import brain as brain_mod  # noqa: E402
import fallback_ai as fb  # noqa: E402
import launcher  # noqa: E402
import updater  # noqa: E402
from commands import parse  # noqa: E402


# ---------------------------------------------------------------- 업데이트
def _keys():
    k = Ed25519PrivateKey.generate()
    pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw,
                                                       serialization.PublicFormat.Raw)).decode()
    return k, pub


def _zip(version="9.0.0", extra=None, top="클로드_음성비서/"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in updater.REQUIRED:
            z.writestr(top + n, version if n == "VERSION" else "x = 1\n")
        for n, data in (extra or {}).items():
            z.writestr(n, data)
    return buf.getvalue()


def _manifest(k, data, version="9.0.0"):
    m = {"version": version, "zip_url": "https://example.invalid/u.zip", "notes": "",
         "sha256": hashlib.sha256(data).hexdigest()}
    m["sig"] = base64.b64encode(k.sign(updater.signed_payload(m))).decode()
    return m


@pytest.fixture
def stage(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "STAGE_DIR", tmp_path / "update_staged")
    monkeypatch.setattr(updater, "READY_FLAG", tmp_path / "update_ready.json")
    return tmp_path


def _serve(monkeypatch, manifest, data):
    def fake_get(url, limit, timeout=30.0):
        if url == "https://example.invalid/m.json":
            return json.dumps(manifest).encode()
        return data
    monkeypatch.setattr(updater, "_get", fake_get)


def test_signed_update_is_staged(stage, monkeypatch):
    k, pub = _keys()
    data = _zip()
    _serve(monkeypatch, _manifest(k, data), data)
    v = updater.check_and_stage({"manifest_url": "https://example.invalid/m.json", "public_key": pub}, "1.0")
    assert v == "9.0.0"
    assert (stage / "update_staged" / "app" / "main.py").exists()
    assert updater.ready_version() == "9.0.0"


def test_wrong_signature_or_hash_is_ignored(stage, monkeypatch):
    k, pub = _keys()
    other, _ = _keys()
    data = _zip()
    cfg = {"manifest_url": "https://example.invalid/m.json", "public_key": pub}
    _serve(monkeypatch, _manifest(other, data), data)            # 남이 서명
    assert updater.check_and_stage(cfg, "1.0") is None
    m = _manifest(k, data)
    _serve(monkeypatch, m, data + b"tampered")                   # 파일이 바뀜
    assert updater.check_and_stage(cfg, "1.0") is None
    m2 = dict(m, zip_url="https://evil.invalid/x.zip")           # 서명 뒤 내용 바꿈
    _serve(monkeypatch, m2, data)
    assert updater.check_and_stage(cfg, "1.0") is None
    assert updater.ready_version() is None


def test_older_version_and_bad_paths(stage, monkeypatch):
    k, pub = _keys()
    data = _zip("1.0")
    _serve(monkeypatch, _manifest(k, data, "1.0"), data)
    assert updater.check_and_stage({"manifest_url": "https://example.invalid/m.json", "public_key": pub},
                                   "2026.12.13.2") is None
    with pytest.raises(ValueError):
        updater.safe_extract(_zip(extra={"../../evil.txt": "x"}, top=""), stage / "x")
    assert updater.vtuple("2026.12.13.10") > updater.vtuple("2026.12.13.2")


def test_only_https():
    with pytest.raises(ValueError):
        updater._get("http://example.invalid/m.json", 10)


def test_launcher_swaps_and_rolls_back(tmp_path, monkeypatch):
    base = tmp_path / "ClaudeVoice"
    prog, staged = base / "program", base / "update_staged"
    for folder, ver in ((prog, "1.0"), (staged, "2.0")):
        (folder / "app").mkdir(parents=True)
        (folder / "app" / "main.py").write_text(f"# {ver}")
        (folder / "VERSION").write_text(ver)
        (folder / "requirements.txt").write_text("pillow\n")
    (prog / "launcher.py").write_text("# 시작기")
    for name, val in (("PROG", prog), ("BASE", base), ("STAGE", staged), ("READY", base / "update_ready.json"),
                      ("BACKUP", base / "update_backup"), ("TRIAL", base / "update_trial.json"),
                      ("LOG", base / "update_log.txt")):
        monkeypatch.setattr(launcher, name, val)
    (base / "update_ready.json").write_text(json.dumps({"version": "2.0"}))
    assert launcher.apply_update("python") is True
    assert (prog / "VERSION").read_text() == "2.0"
    assert (prog / "launcher.py").exists()                  # 시작기는 그대로
    assert (base / "update_trial.json").exists()
    launcher.rollback()                                      # 새 버전이 바로 꺼졌다고 가정
    assert (prog / "VERSION").read_text() == "1.0"
    assert (prog / "app" / "main.py").read_text() == "# 1.0"


def test_release_manifest_verifies_with_shipped_key():
    cfg = json.loads((ROOT / "config" / "update.json").read_text(encoding="utf-8"))
    assert cfg["public_key"] and cfg["manifest_url"].startswith("https://raw.githubusercontent.com/")
    assert updater.check_and_stage(dict(cfg, manifest_url="")) is None   # 주소가 비어 있으면 쉼


def test_update_voice_commands():
    assert parse("업데이트 확인해 줘").kind == "update_check"
    assert parse("지금 몇 버전이야").kind == "version"


# ---------------------------------------------------------------- 다른 AI 로 넘어가기
class _Resp:
    request = None


def _claude_error(kind):
    import anthropic
    try:
        import httpx2 as httpx
    except ImportError:
        import httpx
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    if kind == "credit":
        resp = httpx.Response(400, request=req)
        return anthropic.BadRequestError(
            "Your credit balance is too low to access the Anthropic API.", response=resp, body=None)
    if kind == "auth":
        return anthropic.AuthenticationError("invalid x-api-key", response=httpx.Response(401, request=req),
                                             body=None)
    if kind == "connection":
        return anthropic.APIConnectionError(request=req)
    if kind == "bad":
        return anthropic.BadRequestError("messages: bad", response=httpx.Response(400, request=req), body=None)
    raise ValueError(kind)


def test_classify_claude_errors():
    assert fb.classify_claude_error(_claude_error("credit"))[0] == "credit"
    assert fb.classify_claude_error(_claude_error("auth"))[0] == "auth"
    assert fb.classify_claude_error(_claude_error("connection")) == ("connection", 0)
    assert fb.classify_claude_error(_claude_error("bad")) is None


def _brain(monkeypatch, claude_error=None, providers=("gemini",), fail=(), pro=False,
           order=("gemini", "claude_pro", "claude_api", "gpt", "grok"), key="sk-test"):
    monkeypatch.setenv("GEMINI_API_KEY", "test-g" if "gemini" in providers else "")
    monkeypatch.setenv("OPENAI_API_KEY", "test-o" if "gpt" in providers else "")
    monkeypatch.setenv("XAI_API_KEY", "")
    monkeypatch.setattr(fb, "claude_code_path", lambda settings=None: "/fake/claude" if pro else None)
    monkeypatch.setattr(fb, "GATES", fb.Gates())
    calls = []

    def fake_stream(p, system, messages, max_tokens=700, connect_timeout=6.0, settings=None, cancel=None):
        calls.append(p.label)
        if p.key in fail:
            raise fb.FallbackError(f"{p.label} 429")
        yield "@none 저는 "
        yield f"{p.label}예요. 반가워요."

    monkeypatch.setattr(fb, "stream_chat", fake_stream)
    settings = {"anthropic_api_key": key, "user_name": "민수", "ai_order": list(order),
                "ai_max_tries": 3, "claude_web_search": False}
    b = brain_mod.Brain(settings, "유튜브")

    def fake_claude(user_msg, state):
        calls.append("Claude")
        if claude_error:
            raise _claude_error(claude_error)
        yield "Claude 대답이에요."

    monkeypatch.setattr(b, "_claude_stream", fake_claude)
    return b, calls


def test_gemini_first_by_default(monkeypatch):
    b, calls = _brain(monkeypatch, "credit", pro=True)
    st = {}
    assert list(b.chat_stream("안녕", False, st)) == ["저는 Gemini예요.", "반가워요."]
    assert st["by"] == "Gemini" and calls == ["Gemini"]
    assert b.history[-1]["content"].startswith("저는 Gemini")


def test_gemini_blocked_moves_to_claude_pro(monkeypatch):
    b, calls = _brain(monkeypatch, "credit", pro=True, fail=("gemini",))
    st = {}
    out = list(b.chat_stream("안녕", False, st))
    assert out[0] == "저는 Claude Pro예요." and st["by"] == "Claude Pro"
    assert calls == ["Gemini", "Claude Pro"]


def test_no_gemini_key_uses_claude_pro(monkeypatch):
    b, calls = _brain(monkeypatch, "credit", providers=(), pro=True)
    st = {}
    assert list(b.chat_stream("안녕", False, st))[0] == "저는 Claude Pro예요."
    assert calls == ["Claude Pro"]
    assert b.available


def test_pro_first_order(monkeypatch):
    b, calls = _brain(monkeypatch, "credit", pro=True, order=("claude_pro", "gemini"))
    st = {}
    assert list(b.chat_stream("안녕", False, st))[0] == "저는 Claude Pro예요."


def test_claude_api_first_credit_moves_on_and_rests(monkeypatch):
    b, calls = _brain(monkeypatch, "credit", pro=True, order=("claude_api", "gemini", "claude_pro"))
    st = {}
    out = list(b.chat_stream("안녕", False, st))
    assert out[0] == "저는 Gemini예요." and calls == ["Claude", "Gemini"]
    assert not b.gate.usable()                     # 잔액이 없으면 한동안 Claude API 는 건너뜀
    calls.clear()
    list(b.chat_stream("또 안녕", False, {}))
    assert calls == ["Gemini"]


def test_claude_ok_stays_on_claude(monkeypatch):
    b, calls = _brain(monkeypatch, None, order=("claude_api", "gemini"))
    st = {}
    assert list(b.chat_stream("안녕", False, st)) == ["Claude 대답이에요."]
    assert st["by"] == "Claude" and calls == ["Claude"]


def test_all_fail_and_max_tries(monkeypatch):
    b, calls = _brain(monkeypatch, "credit", providers=("gemini", "gpt"), pro=True,
                      fail=("gemini", "claude_pro", "gpt"))
    b.settings["ai_max_tries"] = 2
    out = list(b.chat_stream("안녕", False, {}))
    assert calls == ["Gemini", "Claude Pro"]
    assert "대답할 수 없어요" in out[0]


def test_only_claude_key_keeps_credit_message(monkeypatch):
    b, _ = _brain(monkeypatch, "credit", providers=(), pro=False)
    out = list(b.chat_stream("안녕", False, {}))
    assert "잔액" in out[0]
    assert "잔액" in list(b.chat_stream("또", False, {}))[0]   # 쉬는 중에도 같은 안내


def test_nothing_connected(monkeypatch):
    b, _ = _brain(monkeypatch, None, providers=(), pro=False, key="")
    assert not b.available
    assert "대답 AI" in list(b.chat_stream("안녕", False, {}))[0]


def test_route_names_and_env_key(tmp_path, monkeypatch):
    assert fb.route_names({"ai_order": ["pro", "google", "nope"]})[:2] == ["claude_pro", "gemini"]
    assert set(fb.route_names({})) == set(fb.ALL_ROUTES)
    monkeypatch.setenv("CLAUDE_VOICE_DATA", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (tmp_path / ".env").write_text("OTHER=1\nGEMINI_API_KEY=old\n", encoding="utf-8")
    fb.save_env_key("GEMINI_API_KEY", "new-key")
    txt = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "OTHER=1" in txt and "GEMINI_API_KEY=new-key" in txt and "old" not in txt
    assert fb.api_key("GEMINI_API_KEY") == "new-key"
    fb.save_env_key("GEMINI_API_KEY", "")
    assert "GEMINI" not in (tmp_path / ".env").read_text(encoding="utf-8")


FAKE_CLAUDE = r"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
prompt = sys.stdin.read()
mode = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mode.txt")).read().strip()
def out(o): print(json.dumps(o, ensure_ascii=False), flush=True)
out({"type": "system", "subtype": "init"})
if os.environ.get("ANTHROPIC_API_KEY") or "--system-prompt-file" not in args or "WebSearch" not in args:
    out({"type": "result", "is_error": True, "result": "bad call"}); sys.exit(0)
if mode == "login":
    out({"type": "assistant", "message": {"model": "<synthetic>", "content": [{"type": "text", "text": "Not logged in · Please run /login"}]}})
    out({"type": "result", "is_error": True, "result": "Not logged in · Please run /login"}); sys.exit(0)
if "--output-format" in args and args[args.index("--output-format") + 1] == "json":
    out({"type": "result", "is_error": False, "result": '{"subject": "", "body": "확인했어"}'}); sys.exit(0)
ev = lambda e: out({"type": "stream_event", "event": e})
ev({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
for t in ["@none 검색해 ", "볼게요."]:
    ev({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": t}})
ev({"type": "content_block_stop", "index": 0})
ev({"type": "content_block_start", "index": 2, "content_block": {"type": "text", "text": ""}})
for t in ["@no", "ne 오늘 서울은 ", "맑아요. " + ("[앞선 대화]" in prompt and "이어서요." or "")]:
    ev({"type": "content_block_delta", "index": 2, "delta": {"type": "text_delta", "text": t}})
ev({"type": "content_block_stop", "index": 2})
out({"type": "result", "is_error": False, "result": "..."})
"""


@pytest.mark.skipif(sys.platform == "win32", reason="가짜 실행 파일은 리눅스에서만")
def test_claude_pro_cli_stream(tmp_path, monkeypatch):
    exe = tmp_path / "claude"
    exe.write_text(FAKE_CLAUDE, encoding="utf-8")
    exe.chmod(0o755)
    (tmp_path / "mode.txt").write_text("ok")
    monkeypatch.setenv("CLAUDE_VOICE_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-must-not-leak")
    monkeypatch.setattr(fb, "GATES", fb.Gates())
    settings = {"claude_pro_path": str(exe), "claude_pro_web_search": True}
    p = fb.get_provider("claude_pro", settings)
    state = {"action": "none"}
    msgs = [{"role": "user", "content": "전에"}, {"role": "assistant", "content": "네"},
            {"role": "user", "content": "날씨"}]
    sents = list(brain_mod._tagged_sentences(fb.stream_chat(p, "sys", msgs, settings=settings), state))
    assert sents == ["검색해 볼게요.", "오늘 서울은 맑아요.", "이어서요."]
    assert fb.complete(p, "sys", "요지", settings=settings).startswith('{"subject"')
    ok, msg = fb.test_route("claude_pro", settings)
    assert ok
    (tmp_path / "mode.txt").write_text("login")
    with pytest.raises(fb.FallbackError):
        list(fb.stream_chat(p, "sys", msgs, settings=settings))
    assert not fb.GATES.usable("claude_pro")       # 로그인 안 됨: 한동안 건너뜀
    assert not fb.ready("claude_pro", settings)


def test_by_label_on_notch():
    from assistant import Assistant
    assert Assistant._by_label("오늘 뭐해", {"by": "Gemini"}) == "오늘 뭐해  · Gemini 답변"
    assert Assistant._by_label("오늘 뭐해", {"by": "Claude"}) == "오늘 뭐해"


def test_update_button_states(monkeypatch):
    monkeypatch.setattr(updater, "update_config", lambda: {"manifest_url": "", "public_key": "x"})
    assert updater.check_now()[0] == "none"
    monkeypatch.setattr(updater, "update_config", lambda: {"manifest_url": "https://example.invalid/m.json", "public_key": "x"})
    monkeypatch.setattr(updater, "ready_version", lambda: None)
    monkeypatch.setattr(updater, "check_and_stage", lambda cfg=None: None)
    assert updater.check_now()[0] == "latest"
    monkeypatch.setattr(updater, "check_and_stage", lambda cfg=None: "9.9.9")
    assert updater.check_now() == ("ready", "9.9.9")

    def boom(cfg=None):
        raise OSError("no net")
    monkeypatch.setattr(updater, "check_and_stage", boom)
    assert updater.check_now()[0] == "error"
