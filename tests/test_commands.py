

def test_simple_math_answers_instantly():
    import commands
    assert commands.parse("2 더하기 3은?").params["say"] == "5예요."
    assert commands.parse("삼십오 곱하기 이").params["say"] == "70이에요."
    assert commands.parse("100 나누기 4는 얼마야").params["say"] == "25예요."
    assert commands.parse("이거 더하기 저거").kind == "chat"
    m = commands.parse("메모장 켜고 안녕하세요라고 적어줘")
    assert m.kind == "multi" and m.params["steps"][1][:2] == ("type_text", {"text": "안녕하세요"})
    assert commands.parse("오늘 일정 적어줘").kind == "chat"


def test_more_everyday_phrases():
    import commands
    p = commands.parse
    assert p("볼륨 최대로").params == {"dir": "set", "amount": 100}
    assert p("소리 반으로").params == {"dir": "set", "amount": 50}
    assert p("음악 꺼").params == {"cmd": "play_pause"}
    assert p("노래 좀 틀어줘").kind == "youtube"
    assert p("창 바꿔").params["keys"] == ["alt", "tab"]
    assert p("컴퓨터 재워").params["cmd"] == "sleep"
    assert p("카톡 와있어?").kind == "notify_read"


def test_what_can_you_do_answers_locally():
    import commands
    assert commands.parse("뭐 할 수 있어").kind == "help"
    assert commands.parse("오늘 뭐 할까").kind == "chat"
