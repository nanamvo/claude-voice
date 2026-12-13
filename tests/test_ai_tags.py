"""AI 내부 표시(@ignore 등)를 절대 소리 내 읽지 않는지."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("APPDATA", tempfile.mkdtemp())
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from brain import _tagged_sentences  # noqa: E402
from text_utils import strip_ai_tags  # noqa: E402


@pytest.mark.parametrize("pieces", [
    ["@ignore"], ["@", "ignore"], ["**@", "ignore**"], ["\n\n@ignore"], ['"@ignore"'], ["@ ignore"],
    ["@IGNORE"], ["＠ignore"], ["@ign", "ore"], ["`@ignore`"],
])
def test_ignore_says_nothing(pieces):
    st = {"action": "none"}
    assert list(_tagged_sentences(iter(pieces), st)) == []
    assert st["action"] == "ignore"


@pytest.mark.parametrize("pieces,action,first", [
    (["@none 네, 알겠어요. 바로 할게요."], "none", "네, 알겠어요."),
    (["@no", "ne 안녕하세요."], "none", "안녕하세요."),
    (["`@end` 안녕히 계세요."], "end", "안녕히 계세요."),
    (["@learn 이걸 새 명령으로 배워 둘까요?"], "propose_learn", "이걸 새 명령으로 배워 둘까요?"),
    (["@none\n\n**좋아요!** 다음에 봬요."], "none", "좋아요! 다음에 봬요."),
])
def test_tag_removed(pieces, action, first):
    st = {"action": "none"}
    out = list(_tagged_sentences(iter(pieces), st))
    assert st["action"] == action and out[0] == first
    assert not any("@" in s or "ignore" in s for s in out)


def test_tag_in_middle_not_spoken():
    st = {"action": "none"}
    out = list(_tagged_sentences(iter(["네 알겠어요. @ignore 그럼"]), st))
    assert all("@" not in s and "ignore" not in s for s in out)


def test_strip_helper():
    assert strip_ai_tags("@ignore") == ""
    assert strip_ai_tags("(@none) 좋아요") == "좋아요"
    assert strip_ai_tags("메일 주소는 a@b.com 이에요") == "메일 주소는 a@b.com 이에요"
