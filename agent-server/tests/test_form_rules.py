"""레파지토리 양식의 조합 규칙 (v4.1.4): 화면(projectForm.ts)과 같은 규칙으로 맞지 않는 값을 버린다"""

from project_setup import ProjectForm


def test_백엔드_유형은_프레임워크를_안_고르면_Spring_Boot():
    form = ProjectForm.parse({"project_type": "backend"})
    assert form.choices["backend_framework"] == "Spring Boot" and form.choices["build_tool"] == "Gradle"


def test_React_전용_상태_관리는_Vue에서_버린다():
    assert "state" not in ProjectForm.parse({"frontend": "Vue", "state": "Zustand"}).choices
    assert ProjectForm.parse({"frontend": "Vue", "state": "Pinia"}).choices["state"] == "Pinia"
    assert "state" not in ProjectForm.parse({"frontend": "React", "state": "Pinia"}).choices


def test_MongoDB에_맞지_않는_ORM은_버린다():
    spring = ProjectForm.parse({"project_type": "backend", "backend_framework": "Spring Boot", "db": "MongoDB", "orm": "Spring Data JPA"})
    assert "orm" not in spring.choices
    nest = ProjectForm.parse({"project_type": "backend", "backend_framework": "NestJS", "db": "MongoDB", "orm": "Drizzle ORM"})
    assert "orm" not in nest.choices
    assert ProjectForm.parse({"project_type": "backend", "backend_framework": "NestJS", "db": "MongoDB", "orm": "Prisma"}).choices["orm"] == "Prisma"
    # 프레임워크 언어에 맞지 않는 ORM도 버린다
    assert "orm" not in ProjectForm.parse({"project_type": "backend", "backend_framework": "NestJS", "db": "MySQL", "orm": "MyBatis"}).choices


import pytest
from unittest.mock import Mock, patch


@pytest.mark.asyncio
async def test_백엔드_유형은_디자인_기준을_만들지_않는다():
    from orchestrator import Orchestrator
    orch = Orchestrator()
    gh = Mock(read_file=Mock(return_value=""))
    form = ProjectForm.parse({"project_type": "backend", "design_refs": "https://example.com"})
    with patch.object(orch, "github", gh), patch("agent_runner.enabled", side_effect=AssertionError("캡처하면 안 된다")):
        note = await orch._commit_design_doc("o/r", form)
    assert "백엔드" in note
    gh.create_pr.assert_not_called()


def test_백엔드_유형은_디자인_레퍼런스를_버린다():
    assert ProjectForm.parse({"project_type": "backend", "design_refs": "https://example.com"}).design_refs == []
    assert ProjectForm.parse({"project_type": "frontend", "design_refs": "https://example.com"}).design_refs == ["https://example.com"]


BACKEND_RULES = "# AGENTS.md\n- **프로젝트 유형**: 백엔드\n- **화면 대상**: 화면 없음\n"


def test_화면이_없는_저장소의_작업은_제목과_상관없이_화면_작업이_아니다():
    import project_flow
    for title in ("회원: 로그인 API", "상품: 목록 조회"):
        assert project_flow.is_screen_task(title)
        assert not project_flow.screen_task(title, BACKEND_RULES)
        assert project_flow.screen_task(title, "- **화면 대상**: 반응형 웹")


@pytest.mark.asyncio
async def test_백엔드_저장소의_기획은_디자인을_건너뛰고_개발로_넘긴다():
    from unittest.mock import AsyncMock
    from agents.planner import PlannerAgent
    agent = PlannerAgent.__new__(PlannerAgent)
    agent.gh = AsyncMock()
    result = await agent._hand_over("o/r", 3, "기획", "회원: 로그인 API", BACKEND_RULES)
    assert "개발" in result["message"]
    agent.gh.assert_any_await("replace_label_group", "o/r", 3, "stage/", "stage/development")
