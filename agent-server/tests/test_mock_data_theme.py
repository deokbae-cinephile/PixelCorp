"""목 데이터 내용이 서비스와 맞게: 기획자·디자이너·개발자 지침에 규칙이 들어 있다 (v4.1.1, wavve-copy-3 '오늘의 메뉴')"""

from agents.base import load_skill


def test_개발자_지침은_목_데이터를_서비스_개요와_정해진_이름대로_만들게_한다():
    text = load_skill("development")
    assert "Mock data" in text and "service overview" in text and "lorem ipsum" in text


def test_기획서_지침은_화면_작업의_영역_제목과_예시_항목을_적게_한다():
    assert "section titles" in load_skill("planner", "기획서 지침")


def test_디자이너_지침은_레퍼런스의_영역_제목을_옮기게_한다():
    assert "section titles" in load_skill("designer")
