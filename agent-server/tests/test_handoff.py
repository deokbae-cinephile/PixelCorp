"""개발 에이전트가 앞 작업·대표 요청을 이어받는지 (인수인계, 빈 응답 재시도)"""

from unittest.mock import Mock, patch

import pytest
from unittest.mock import AsyncMock
from agents.development import DevelopmentAgent, BRIEF_RETRY


@pytest.mark.asyncio
async def test_development_retries_once_with_brief_instruction_when_empty():
    """생각만 하다 한도에 걸려 본문이 비면, 생각을 줄이라는 지시를 붙여 한 번 더 묻는다"""
    llm = Mock(chat=AsyncMock(side_effect=["", "===FILE: a.ts===\nx\n===END_FILE==="]))
    agent = DevelopmentAgent(llm, Mock())
    out = await agent._ask([{"role": "system", "content": "s"}, {"role": "user", "content": "u"}])
    assert out.startswith("===FILE")
    retry_messages = llm.chat.await_args_list[1].args[0]
    assert retry_messages[-1]["content"] == "u" + BRIEF_RETRY and retry_messages[0]["content"] == "s"


def test_status_step_is_always_none_after_planning_stage_removed():
    """v2.0.0: 기획·디자인 단계가 없어 current.step은 늘 None이다 (응답 형식은 그대로 둔다)"""
    from orchestrator import Orchestrator
    orch = Orchestrator()
    orch._current = {"repo": "o/r", "issue": 10, "stage": "development", "started_at": 0}
    orch._current_agent = Mock(step="design")
    with patch.object(orch.github, "remaining_requests", return_value=None):
        assert orch.status()["current"]["step"] is None
