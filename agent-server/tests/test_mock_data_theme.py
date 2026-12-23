"""목 데이터 내용이 서비스와 맞게: 개발자 지침에 규칙이 들어 있다 (v4.1.1, wavve-copy-3 '오늘의 메뉴')"""

from agents.base import load_skill


def test_개발자_지침은_목_데이터를_서비스_개요와_정해진_이름대로_만들게_한다():
    text = load_skill("development")
    assert "Mock data" in text and "service overview" in text and "lorem ipsum" in text


