"""말이 끝났는지 짐작해서, 조용해진 뒤 얼마나 더 기다릴지 정함 (밀리초).

"유튜브 꺼 줘"처럼 끝난 말이면 빨리 대답하고, "근데 그거 있잖아…"처럼 이어질 말이면
말을 끊지 않게 더 기다림. 말이 빠르거나 중간에 쉬어도 잘리지 않게 하는 게 먼저."""
from __future__ import annotations

import re

QUICK, NORMAL, LONG = 650, 850, 1400

# 이어질 게 분명한 끝: 이음말·토씨·머뭇거림
_GOING_ON = re.compile(
    r"(그리고|근데|그런데|그래서|그러니까|그니까|아니면|하고|이랑|랑|에서|으로|로|를|을|은|는|의|도|에|에게|한테|"
    r"는데|은데|인데|면서|려고|하면|으면|면|어서|아서|해서|니까|좀|그게|뭐냐|뭐지|있잖아)$"
    r"|(?:^|\s)(그|저|그거|저거|저기|음+|어+|으+|막|아니\s*그)$")
# 말이 끝난 꼴: 시키는 말·묻는 말·맺는 말
_DONE = re.compile(
    r"(줘|줘요|주세요|해|해요|하자|할래|해라|야|이야|요|까|니|냐|래|다|네|죠|세요|돼|됨|켜|꺼|틀어|멈춰|그만|"
    r"알겠어|고마워|됐어|맞아|아니|응|ㅇㅋ|오케이)$")


def hold_ms(text: str) -> int:
    t = (text or "").strip()
    if not t:
        return NORMAL
    if t[-1] in "?!.":
        return QUICK                # 받아쓰기가 문장 끝 부호를 붙였으면 끝난 말
    t = t.rstrip(" ,~")
    words = t.split()
    if _GOING_ON.search(t):
        return LONG
    if _DONE.search(t):
        return QUICK
    if len(words) == 1 and len(t) <= 3:
        return 1200                 # "클로드" 처럼 부르기만 했을 때는 다음 말을 기다림
    return NORMAL
