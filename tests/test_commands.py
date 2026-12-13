

def test_simple_math_answers_instantly():
    import commands
    assert commands.parse("2 더하기 3은?").params["say"] == "5예요."
    assert commands.parse("삼십오 곱하기 이").params["say"] == "70이에요."
    assert commands.parse("100 나누기 4는 얼마야").params["say"] == "25예요."
    assert commands.parse("이거 더하기 저거").kind == "chat"
    m = commands.parse("메모장 켜고 안녕하세요라고 적어줘")
    assert m.kind == "multi" and m.params["steps"][1][:2] == ("type_text", {"text": "안녕하세요"})
    assert commands.parse("오늘 일정 적어줘").kind == "chat"
