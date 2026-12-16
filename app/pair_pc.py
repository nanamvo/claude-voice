"""집 PC 를 클로드 서버에 6자리 번호로 붙입니다 (긴 접속 열쇠를 직접 붙여 넣지 않아도 되게).

    python pair_pc.py https://<서버 주소> 123456

번호를 서버에 주고 받은 접속 열쇠는 이 PC 의 .env(CLAUDE_SERVER_TOKEN)에만 저장하고, 화면·로그에는 적지 않습니다.
서버 주소는 설정(server_url)에 저장합니다. 설정 창 '어디서든' 탭과 서버_올리기 스크립트가 함께 씁니다."""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request


def connect(server_url: str, code: str, timeout: float = 10) -> tuple[bool, str]:
    """(성공 여부, 지훈님께 보여 줄 말). 열쇠 값은 돌려주지 않음."""
    import server_link
    url = (server_url or "").strip()
    if url and "://" not in url:
        url = "https://" + url
    base = server_link.http_url(url)
    raw = (code or "").strip().lower()
    code = raw if re.fullmatch(r"[a-z0-9]{20,64}", raw) else re.sub(r"\D", "", raw)
    if not base:
        return False, "서버 주소는 https:// 로 시작해야 해요."
    if len(code) != 6 and len(code) < 20:
        return False, "연결 번호 6자리를 넣어 주세요."
    req = urllib.request.Request(base + "/api/pair", data=json.dumps({"code": code}).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            tok = str(json.loads(r.read().decode("utf-8")).get("token", "")).strip()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            return False, "번호를 여러 번 틀려서 잠깐 막혔어요. 1분 뒤에 다시 해 주세요."
        return False, "번호가 맞지 않거나 시간이 지났어요. 새 번호를 받아 주세요."
    except Exception as e:  # noqa: BLE001
        return False, f"서버에 닿지 못했어요 ({type(e).__name__}). 주소를 확인해 주세요."
    if not tok:
        return False, "서버가 열쇠를 주지 않았어요."
    import fallback_ai
    from config import load_settings, save_settings
    fallback_ai.save_env_key("CLAUDE_SERVER_TOKEN", tok)
    s = load_settings()
    s["server_url"] = base
    save_settings(s)
    return True, "서버에 연결했어요. 1분 안에 비서가 서버에 붙어요."


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("사용법: python pair_pc.py https://서버주소 123456")
        sys.exit(2)
    ok, msg = connect(sys.argv[1], sys.argv[2])
    print(msg)
    sys.exit(0 if ok else 1)
