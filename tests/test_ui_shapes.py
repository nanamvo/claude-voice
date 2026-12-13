import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import pytest  # noqa: E402

pytest.importorskip("tkinter")
import ui_shapes as UI  # noqa: E402


def px(v):
    return int(v)


def test_round_is_capsule_square_is_win11():
    UI._state["shape"] = "round"
    assert UI.radius(34, "control", px) == 17
    assert UI.radius(22, "knob", px) == 11
    UI._state["shape"] = "square"
    assert UI.radius(34, "control", px) == 4
    assert UI.radius(200, "card", px) == 8
    UI._state["shape"] = "round"


def test_shape_names():
    assert [k for k, _ in UI.SHAPES] == ["round", "square"]


def test_fields_are_rounded_rect_not_capsule():
    UI._state["shape"] = "round"
    assert UI.radius(34, "field", px) == 10
    UI._state["shape"] = "square"
    assert UI.radius(34, "field", px) == 4
    UI._state["shape"] = "round"


def test_segmented_shared_variable_selects_nothing_for_other_values():
    """노치 모양 두 줄(빛 구슬 / 선 물결)이 같은 값을 나눠 써도, 다른 줄 값이면 아무것도 안 골라진 것으로."""
    import ui_shapes
    seg = ui_shapes.Segmented.__new__(ui_shapes.Segmented)
    seg.opts = [("sphere", "별빛 구"), ("rings", "빛 고리")]
    class V:
        def get(self):
            return "aurora"
    seg.var = V()
    assert seg._index() == -1
