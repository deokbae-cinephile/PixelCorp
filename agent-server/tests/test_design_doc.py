"""디자인 기준 작성(qwen + 브라우저)과 화면 작업이 함께 쓰는 레퍼런스 캡처·분석 지시 (v2.0.0)"""
from unittest.mock import Mock, patch

import design_doc


def test_design_doc_task_puts_korean_first_and_captures_full_layout():
    task = design_doc.design_doc_task(["https://example.com"])
    assert task.startswith(design_doc._KOREAN) and task.rstrip().endswith(design_doc._KOREAN)
    # 전체 레이아웃(전체 페이지 캡처)을 절대 경로로 열어 보고, 구조를 분석해 값으로 적게 한다
    assert "https://example.com" in task and "fullPage" in task and "/task/shots/" in task
    assert "구조를 분석" in task and "16진수" in task and design_doc.DESIGN_PATH in task


def test_reference_steps_are_empty_without_references():
    assert design_doc.reference_steps([]) == ""
    assert "레퍼런스가 없습니다" in design_doc.design_doc_task([])


def test_design_refs_are_read_from_agents_md_reference_item_only():
    agents_md = (
        "## 5. 프로젝트 도메인 및 기능 명세\n"
        "- **서비스 개요**: 영화 대여점 https://not-a-ref.example\n"
        "- **디자인 레퍼런스**:\n"
        "  - https://bingebrowse.net/\n"
        "  - 레트로 느낌 (https://ref2.example/page).\n"
        "- **배포**: 나중에\n"
    )
    assert design_doc.design_refs(agents_md) == ["https://bingebrowse.net/", "https://ref2.example/page"]
    assert design_doc.design_refs("# 규칙만 있음") == []


def test_design_doc_too_short_is_rejected():
    with patch.object(design_doc, "_run", return_value=Mock(result="오류")):
        assert design_doc.write_design_doc("o/r", []) is None
    with patch.object(design_doc, "_run", return_value=Mock(result="# 디자인 기준\n" + "가" * 400)):
        assert design_doc.write_design_doc("o/r", []).startswith("# 디자인 기준")


def test_fake_tool_call_text_is_not_a_design_doc():
    fake = "<thought>\n살펴보겠습니다\n</thought>\n\n<read path=\"AGENTS.md\"/>\n\n<playwright_browser_navigate url=\"https://x\"/>\n" + "가" * 400
    real = "# 디자인 기준\n\n## 색\n- 배경 `#111111`\n" + "가" * 400
    calls = iter([Mock(result=fake), Mock(result=real)])
    with patch.object(design_doc, "_run", side_effect=lambda *a, **k: next(calls)):
        assert design_doc.write_design_doc("o/r", []).startswith("# 디자인 기준")
    with patch.object(design_doc, "_run", return_value=Mock(result=fake)):
        assert design_doc.write_design_doc("o/r", []) is None


def test_design_doc_uses_the_developer_model(monkeypatch):
    """v2.0.0: 디자인 기준도 개발자가 쓴다 (옛 DESIGNER_MODEL은 보지 않는다)"""
    monkeypatch.setenv("DEVELOPMENT_MODEL", "qwen-test")
    monkeypatch.setenv("DESIGNER_MODEL", "designer-test")
    assert design_doc.model() == "qwen-test"


def test_디자인_기준은_브라우저_조작과_분량을_줄여서_쓴다():
    """값을 뽑는 browser_evaluate를 13번, 클릭까지 하며 25분이 걸렸다 → 캡처 1장씩, 값 추출은 한두 번으로"""
    task = design_doc.design_doc_task(["https://example.com"])
    assert "1장씩" in task and "browser_evaluate" in task and "클릭" in task


def test_서버가_뽑은_레퍼런스_값은_그대로_쓰라고_지시한다():
    task = design_doc.design_doc_task(["https://example.com"], reference_values="- 배경색 rgb(27, 27, 27)")
    assert "rgb(27, 27, 27)" in task and "그대로" in task


def test_디자인_기준은_개발자가_풀페이지인지_판단해_적는다():
    """뷰포트 전체 폭을 쓰는 레퍼런스를 고정 폭으로 옮기지 않게 레이아웃 방식을 값으로 판단한다"""
    task = design_doc.design_doc_task(["https://example.com"])
    assert "개발자" in task and "디자이너" not in task
    assert "풀페이지" in task and "innerWidth" in task


def test_레퍼런스가_없으면_재지_말고_서비스에_맞게_정한다():
    task = design_doc.design_doc_task([])
    assert "innerWidth" not in task and "레이아웃 방식" in task


def test_창_폭을_바꾸고_축소해서_레이아웃을_판단한다():
    """한 폭에서만 재면 넓은 고정 폭과 풀페이지를 구분하지 못한다: 창 폭을 바꿔 영역 폭이 따라 늘어나는지 본다 (2026-12-22 대표 결정)"""
    task = design_doc.design_doc_task(["https://example.com"])
    assert "browser_resize" in task and "1280" in task and "2560" in task
    assert "zoom" in task


def test_풀페이지는_모든_폭에서_창_폭과_같고_max_width가_없을_때다():
    """폭이 늘어나기만 해서는 75%·max-width 같은 고정 폭을 풀페이지로 잘못 본다 (CodeRabbit 지적)"""
    task = design_doc.design_doc_task(["https://example.com"])
    assert "max-width" in task and "모든 창 폭" in task


def test_디자인_기준은_끝까지_스크롤해_찍고_푸터까지_영역을_하나씩_적는다():
    """'클릭·스크롤로 둘러보지 않는다' 지시 때문에 아래 목록이 빈 채로 찍히고 영역 표가 '5~n'으로 뭉뚱그려졌다"""
    import design_doc
    task = design_doc.design_doc_task(["https://www.example.com/"])
    assert "끝까지" in task and "스크롤" in task and "푸터" in task
    assert "클릭·스크롤로 다른 화면을 둘러보지 않습니다" not in task
    steps = design_doc.reference_steps(["https://www.example.com/"])
    assert "끝까지" in steps


def test_서버가_뽑은_값이_있으면_다시_뽑거나_파일로_만들게_하지_않는다():
    """모델이 서버가 이미 저장하는 reference.json을 다시 만들어 작성이 30분을 넘겼다 (2026-12-23)"""
    task = design_doc.design_doc_task(["https://example.com"], "- 배경: #000000")
    assert "reference.json`은 서버가 저장하니 만들지" in task
    assert "다시 뽑지 않" in task
    assert "browser_evaluate 한두 번으로" not in task
    # 값이 없으면(서버가 찍지 못함) 모델이 직접 뽑는다
    plain = design_doc.design_doc_task(["https://example.com"])
    assert "browser_evaluate 한두 번으로" in plain and "다시 뽑지 않" not in plain
