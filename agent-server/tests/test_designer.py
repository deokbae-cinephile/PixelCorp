"""디자인 기준 작성(qwen + 브라우저)과 화면 작업이 함께 쓰는 레퍼런스 캡처·분석 지시 (v2.0.0)"""
from unittest.mock import Mock, patch

import designer


def test_design_doc_task_puts_korean_first_and_captures_full_layout():
    task = designer.design_doc_task(["https://example.com"])
    assert task.startswith(designer._KOREAN) and task.rstrip().endswith(designer._KOREAN)
    # 전체 레이아웃(전체 페이지 캡처)을 절대 경로로 열어 보고, 구조를 분석해 값으로 적게 한다
    assert "https://example.com" in task and "fullPage" in task and "/task/shots/" in task
    assert "구조를 분석" in task and "16진수" in task and designer.DESIGN_PATH in task


def test_reference_steps_are_empty_without_references():
    assert designer.reference_steps([]) == ""
    assert "레퍼런스가 없습니다" in designer.design_doc_task([])


def test_design_refs_are_read_from_agents_md_reference_item_only():
    agents_md = (
        "## 5. 프로젝트 도메인 및 기능 명세\n"
        "- **서비스 개요**: 영화 대여점 https://not-a-ref.example\n"
        "- **디자인 레퍼런스**:\n"
        "  - https://bingebrowse.net/\n"
        "  - 레트로 느낌 (https://ref2.example/page).\n"
        "- **배포**: 나중에\n"
    )
    assert designer.design_refs(agents_md) == ["https://bingebrowse.net/", "https://ref2.example/page"]
    assert designer.design_refs("# 규칙만 있음") == []


def test_design_doc_too_short_is_rejected():
    with patch.object(designer, "_run", return_value=Mock(result="오류")):
        assert designer.write_design_doc("o/r", []) is None
    with patch.object(designer, "_run", return_value=Mock(result="# 디자인 기준\n" + "가" * 400)):
        assert designer.write_design_doc("o/r", []).startswith("# 디자인 기준")


def test_fake_tool_call_text_is_not_a_design_doc():
    fake = "<thought>\n살펴보겠습니다\n</thought>\n\n<read path=\"AGENTS.md\"/>\n\n<playwright_browser_navigate url=\"https://x\"/>\n" + "가" * 400
    real = "# 디자인 기준\n\n## 색\n- 배경 `#111111`\n" + "가" * 400
    calls = iter([Mock(result=fake), Mock(result=real)])
    with patch.object(designer, "_run", side_effect=lambda *a, **k: next(calls)):
        assert designer.write_design_doc("o/r", []).startswith("# 디자인 기준")
    with patch.object(designer, "_run", return_value=Mock(result=fake)):
        assert designer.write_design_doc("o/r", []) is None


def test_design_doc_uses_the_designer_model(monkeypatch):
    """디자인 기준은 디자이너의 일: 디자이너 모델을 따로 정했으면 그 모델로, 아니면 개발자와 같은 모델로 쓴다"""
    monkeypatch.setenv("DEVELOPMENT_MODEL", "qwen-test")
    monkeypatch.delenv("DESIGNER_MODEL", raising=False)
    monkeypatch.setenv("SETTINGS_FILE", "/nonexistent/settings.json")
    assert designer.model() == "qwen-test"
    # v4.0.0: DESIGN.md는 디자이너의 일이라 디자이너 모델을 쓴다
    monkeypatch.setenv("DESIGNER_MODEL", "designer-test")
    assert designer.model() == "designer-test"


def test_디자인_기준은_브라우저_조작과_분량을_줄여서_쓴다():
    """test-4: 값을 뽑는 browser_evaluate를 13번, 클릭까지 하며 25분이 걸렸다 → 캡처 1장씩, 값 추출은 한두 번으로"""
    task = designer.design_doc_task(["https://example.com"])
    assert "1장씩" in task and "browser_evaluate" in task and "클릭" in task


def test_서버가_뽑은_레퍼런스_값은_그대로_쓰라고_지시한다():
    task = designer.design_doc_task(["https://example.com"], reference_values="- 배경색 rgb(27, 27, 27)")
    assert "rgb(27, 27, 27)" in task and "그대로" in task


def test_디자인_기준은_디자이너가_풀페이지인지_판단해_적는다():
    """wavve처럼 뷰포트 전체 폭을 쓰는 레퍼런스를 고정 폭으로 옮기지 않게 레이아웃 방식을 값으로 판단한다"""
    task = designer.design_doc_task(["https://example.com"])
    assert "디자이너" in task and "풀스택 개발자" not in task
    assert "풀페이지" in task and "innerWidth" in task


def test_디자인_명세도_레이아웃_방식을_따른다():
    from agents.base import load_skill
    spec = load_skill("designer")
    assert "full-page" in spec and "max-width" in spec


def test_레퍼런스가_없으면_재지_말고_서비스에_맞게_정한다():
    task = designer.design_doc_task([])
    assert "innerWidth" not in task and "레이아웃 방식" in task


def test_창_폭을_바꾸고_축소해서_레이아웃을_판단한다():
    """한 폭에서만 재면 넓은 고정 폭과 풀페이지를 구분하지 못한다: 창 폭을 바꿔 영역 폭이 따라 늘어나는지 본다 (2026-12-22 대표 결정)"""
    task = designer.design_doc_task(["https://example.com"])
    assert "browser_resize" in task and "1280" in task and "2560" in task
    assert "zoom" in task


def test_풀페이지는_모든_폭에서_창_폭과_같고_max_width가_없을_때다():
    """폭이 늘어나기만 해서는 75%·max-width 같은 고정 폭을 풀페이지로 잘못 본다 (CodeRabbit 지적)"""
    task = designer.design_doc_task(["https://example.com"])
    assert "max-width" in task and "모든 창 폭" in task


def test_디자이너는_끝까지_스크롤해_찍고_푸터까지_영역을_하나씩_적는다():
    """wavve-copy-6: '클릭·스크롤로 둘러보지 않는다' 지시 때문에 아래 목록이 빈 채로 찍히고 영역 표가 '5~n'으로 뭉뚱그려졌다"""
    import designer
    task = designer.design_doc_task(["https://www.wavve.com/"])
    assert "끝까지" in task and "스크롤" in task and "푸터" in task
    assert "클릭·스크롤로 다른 화면을 둘러보지 않습니다" not in task
    steps = designer.reference_steps(["https://www.wavve.com/"])
    assert "끝까지" in steps
