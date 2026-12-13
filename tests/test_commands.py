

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


def test_date_questions_answer_locally():
    import datetime as dt
    import commands
    now = dt.datetime(2026, 12, 13, 20, 0)
    assert commands.date_answer("크리스마스까지 며칠 남았어", now) == "크리스마스까지 12일 남았어요. 12월 25일 금요일이에요."
    assert commands.date_answer("다음 주 금요일 며칠이야", now) == "다음 주 금요일은 12월 18일이에요."
    assert commands.date_answer("3월 1일 무슨 요일이야", now) == "3월 1일은 월요일이에요."
    assert commands.date_answer("택배 내일 언제 와", now) is None
    assert commands.date_answer("배송 며칠 걸려", now) is None


def test_phrase_sweep_two():
    import commands
    p = commands.parse
    assert p("유튜브 좀 틀어봐").params["query"] is None
    assert p("네이버에서 맛집 찾아줘").params == {"query": "맛집", "engine": "naver"}
    assert p("삼성전자 주가").kind == "web_answer"
    assert p("이 사진 뭐야").kind == "screen_ask"
    assert p("아래로 내려").params["dir"] == "down"
    assert p("바탕 화면").params == {"op": "desktop"}
    assert p("캡처해서 저장해").params["keys"] == ["win", "printscreen"]


def test_percent_and_discount_answer_locally():
    import commands
    assert commands.parse("3만원의 15%는 얼마야").params["say"] == "4,500원이에요."
    assert commands.parse("5만원에서 20% 할인하면 얼마야").params["say"] == "40,000원이에요. 10,000원 할인돼요."
    assert commands.parse("200의 2퍼센트").params["say"] == "4예요."
