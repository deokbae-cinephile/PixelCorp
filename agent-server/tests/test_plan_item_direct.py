"""v2.0.0 흐름: 에이전트는 개발자 하나, ROADMAP 작업은 착수 없이 바로 개발 (2026-12-23 대표 결정).
wavve-copy-8: 개발 지시 1만 자 중 79%가 기획서·디자인 명세였고, 화면 작업이 40분 안에 끝나지 않았다(역할 분리 전 27~28분)"""
from unittest.mock import AsyncMock, Mock, patch

import pytest

from agents.development import DevelopmentAgent
from agents.kickoff_agent import KickoffAgent
from orchestrator import Orchestrator
from task_types import ANSWER_HEADER, KICKOFF_DONE, KICKOFF_STARTED, PLAN_HEADER, Stage

PLAN_BODY = "<!-- plan-item: parent=1 order=5 -->\n홈 (하단)\n\n#1 계획의 5번째 작업"


@pytest.mark.asyncio
async def test_ROADMAP_작업은_착수_기록이_없어도_착수로_돌려보내지_않는다():
    orch = Orchestrator()
    gh = Mock(get_issue=Mock(return_value={"number": 13, "body": PLAN_BODY}), get_comments=Mock(return_value=[]),
              open_agent_pull=Mock(return_value=None))
    with patch.object(orch, "github", gh):
        assert await orch._needs_kickoff("o/r", 13) is False
        gh.get_issue.return_value = {"number": 3, "body": "일반 이슈"}
        assert await orch._needs_kickoff("o/r", 3) is True
        # 착수를 거친 이슈(옛 이슈는 기획서)는 다시 착수하지 않는다
        for mark in (KICKOFF_STARTED, PLAN_HEADER):
            gh.get_comments.return_value = [{"body": f"{mark}: 확인"}]
            assert await orch._needs_kickoff("o/r", 3) is False


def test_개발_지시에는_대표_답변과_재작업_사유만_넣는다():
    comments = [{"body": f"{PLAN_HEADER}\n옛 기획서"}, {"body": "## 🎨 디자인 명세\n옛 명세"},
                {"body": f"{ANSWER_HEADER}\n\n- 메뉴: 7개"}, {"body": "## ↩️ 대기로 돌려보냈어요\n\n**사유:** 배너가 없음"}]
    context = DevelopmentAgent._issue_context(comments)
    assert "메뉴: 7개" in context and "배너가 없음" in context
    assert "옛 기획서" not in context and "옛 명세" not in context


@pytest.mark.asyncio
async def test_착수에서_물을_것이_없으면_기획서_없이_개발로_넘긴다(monkeypatch):
    monkeypatch.setenv("SETTINGS_FILE", "/nonexistent/settings.json")
    gh = Mock(get_issue=Mock(return_value={"number": 3, "title": "로그인 버튼", "body": "본문", "labels": []}),
              get_comments=Mock(return_value=[]), get_agents_md=Mock(return_value="# 규칙"))
    llm = Mock(chat=AsyncMock(return_value="NONE"))
    result = await KickoffAgent(llm, gh).execute({"repo": "o/r", "issue_number": 3})
    bodies = [c.args[2] for c in gh.add_comment.call_args_list]
    # 착수를 마친 표식: 그 뒤 앞 작업을 기다린 시간을 착수로 세지 않는다
    assert bodies[0] == f"{KICKOFF_STARTED}: 개발자가 이슈를 확인하고 있어요." and bodies[1].startswith(KICKOFF_DONE) and len(bodies) == 2
    gh.replace_label_group.assert_called_once_with("o/r", 3, "stage/", "stage/development")
    assert result["status"] == "success"


@pytest.mark.asyncio
async def test_착수에서_물으면_답을_기다린다(monkeypatch):
    monkeypatch.setenv("SETTINGS_FILE", "/nonexistent/settings.json")
    gh = Mock(get_issue=Mock(return_value={"number": 3, "title": "로그인 버튼", "body": "본문", "labels": []}),
              get_comments=Mock(return_value=[]), get_agents_md=Mock(return_value="# 규칙"))
    llm = Mock(chat=AsyncMock(return_value='[{"question": "버튼 위치?", "options": ["헤더", "본문"], "recommended": 0}]'))
    result = await KickoffAgent(llm, gh).execute({"repo": "o/r", "issue_number": 3})
    assert result["status"] == "waiting" and len(result["data"]["questions"]) == 1
    gh.replace_label_group.assert_not_called()


def test_디자인_단계는_없고_옛_디자인_라벨은_개발로_옮긴다():
    from task_types import LEGACY_STAGES
    assert [s.value for s in Stage] == ["pending", "kickoff", "development", "qa"]
    assert LEGACY_STAGES["design"] == "development"


@pytest.mark.asyncio
async def test_착수_칸에_있는_ROADMAP_작업도_묻지_않고_개발로_넘긴다(monkeypatch):
    """옛 방식으로 미리 착수해 라벨이 착수로 남은 작업"""
    monkeypatch.setenv("SETTINGS_FILE", "/nonexistent/settings.json")
    gh = Mock(get_issue=Mock(return_value={"number": 14, "title": "홈: 영화 목록", "body": PLAN_BODY, "labels": ["stage/kickoff"]}),
              get_comments=Mock(return_value=[]), get_agents_md=Mock(return_value="# 규칙"))
    llm = Mock(chat=AsyncMock(return_value='[{"question": "?", "options": ["가", "나"], "recommended": 0}]'))
    result = await KickoffAgent(llm, gh).execute({"repo": "o/r", "issue_number": 14})
    llm.chat.assert_not_awaited()
    assert result["status"] == "success"
    gh.replace_label_group.assert_called_once_with("o/r", 14, "stage/", "stage/development")
