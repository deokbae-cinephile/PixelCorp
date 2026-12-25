"""오케스트레이터 진행 이벤트 테스트"""
import asyncio
import pytest
from unittest.mock import AsyncMock, patch

from orchestrator import Orchestrator, Stage, Task


@pytest.mark.asyncio
async def test_agent_events_are_broadcast():
    orch = Orchestrator()
    agent = AsyncMock()
    agent.execute.return_value = {"status": "success", "output": {}}
    task = Task(stage=Stage.DEVELOPMENT, issue_number=1, repo_owner="o", repo_name="r")

    with patch.object(orch, "get_agent", return_value=agent), \
         patch.object(orch.github, "get_issue", return_value={"body": "", "labels": ["stage/development"]}), \
         patch("websocket.manager.broadcast", new=AsyncMock()) as broadcast, \
         patch.object(orch.cache, "save"):
        await orch._execute_task(task)

    types = [c.args[0]["type"] for c in broadcast.call_args_list]
    assert types == ["agent_started", "agent_finished"]


@pytest.mark.asyncio
async def test_agent_failure_is_broadcast():
    orch = Orchestrator()
    agent = AsyncMock()
    agent.execute.side_effect = RuntimeError("boom")
    task = Task(stage=Stage.DEVELOPMENT, issue_number=1, repo_owner="o", repo_name="r")

    with patch.object(orch, "get_agent", return_value=agent), \
         patch.object(orch.github, "get_issue", return_value={"body": "", "labels": ["stage/development"]}), \
         patch.object(orch.github, "add_comment"), \
         patch("websocket.manager.broadcast", new=AsyncMock()) as broadcast:
        with pytest.raises(RuntimeError):
            await orch._execute_task(task)

    types = [c.args[0]["type"] for c in broadcast.call_args_list]
    assert types == ["agent_started", "agent_failed"]


# ---- QA 단계와 연쇄 실행 ----

@pytest.mark.asyncio
async def test_pending_moves_to_kickoff_without_agent():
    """대기에서 차례가 오면 착수로 옮긴다 (착수는 개발 전에 반드시 거친다)"""
    orch = Orchestrator()
    task = Task(stage=Stage.PENDING, issue_number=7, repo_owner="o", repo_name="r")

    with patch.object(orch, "get_agent") as get_agent, \
         patch.object(orch.github, "get_issue", return_value={"body": "그냥 이슈", "labels": ["stage/pending"]}), \
         patch.object(orch.github, "get_comments", return_value=[]), \
         patch.object(orch.github, "replace_label_group") as relabel, \
         patch.object(orch, "process_stage", new=AsyncMock()) as process, \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch._execute_task(task)

    get_agent.assert_not_called()
    relabel.assert_called_once_with("o/r", 7, "stage/", "stage/kickoff")
    process.assert_awaited_once_with("kickoff", 7, "o/r", chained=True)


@pytest.mark.asyncio
async def test_kickoff_question_waits_for_answer_without_advancing():
    """착수에서 개발자가 질문하면 답변 대기 목록에 올리고 그 이슈만 착수 칸에서 기다린다 (다음 단계로 넘기지 않는다)"""
    orch = Orchestrator()
    planner = AsyncMock()
    planner.execute.return_value = {"status": "waiting", "message": "", "data": {"questions": [{"question": "?", "options": ["가", "나"], "recommended": 0}]}}
    task = Task(stage=Stage.KICKOFF, issue_number=41, repo_owner="o", repo_name="wait")

    with patch.object(orch, "get_agent", return_value=planner), \
         patch.object(orch.github, "get_issue", return_value={"body": "이슈", "labels": ["stage/kickoff"]}), \
         patch.object(orch, "_advance", new=AsyncMock()) as advance, \
         patch("websocket.manager.broadcast", new=AsyncMock()) as broadcast, \
         patch("orchestrator.mac_notify.notify") as notify, patch("orchestrator.QUESTION_NOTIFY_DELAY", 0), \
         patch.object(orch.cache, "save"):
        await orch._execute_task(task)
        # 질문 알림은 잠시 뒤 아직 답을 기다릴 때 보낸다
        await asyncio.gather(*orch._question_alerts)

    from approval import get_approval_queue
    assert get_approval_queue().get_approval_status(41, "kickoff", "o/wait")["status"] == "pending"
    advance.assert_not_awaited()
    notify.assert_called_once()
    assert any(c.args[0].get("type") == "question_updated" for c in broadcast.await_args_list)


@pytest.mark.asyncio
async def test_development_without_plan_goes_to_kickoff_first():
    """착수 기록 없이 개발 칸에 온 이슈(대표가 카드를 바로 옮긴 경우)는 착수부터 한다. 옛 이슈의 기획서가 있으면 개발한다"""
    orch = Orchestrator()
    task = Task(stage=Stage.DEVELOPMENT, issue_number=9, repo_owner="o", repo_name="r")
    developer = AsyncMock()
    developer.execute.return_value = {"status": "success", "data": {}}

    with patch.object(orch, "get_agent", return_value=developer) as get_agent, \
         patch.object(orch.github, "get_issue", return_value={"body": "이슈", "labels": ["stage/development"]}), \
         patch.object(orch.github, "get_comments", return_value=[]), \
         patch.object(orch.github, "open_agent_pull", return_value=None), \
         patch.object(orch.github, "replace_label_group") as relabel, \
         patch.object(orch, "process_stage", new=AsyncMock()) as process, \
         patch("websocket.manager.broadcast", new=AsyncMock()), \
         patch.object(orch.cache, "save"):
        await orch._execute_task(task)
        get_agent.assert_not_called()
        relabel.assert_called_once_with("o/r", 9, "stage/", "stage/kickoff")
        process.assert_awaited_once_with("kickoff", 9, "o/r", chained=True)

        orch.github.get_comments.return_value = [{"body": "## 📋 기획서\n\n### 목표"}]
        await orch._execute_task(task)
        developer.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_qa_stage_resumes_watch_or_finishes_merged_issue():
    """QA 칸: 열린 PR이 있으면 감시를 붙이고, 병합까지 끝났으면 병합 뒤 처리를, 둘 다 아니면 개발로 되돌린다 (에이전트 없음)"""
    orch = Orchestrator()
    task = Task(stage=Stage.QA, issue_number=6, repo_owner="o", repo_name="r")
    pr = {"number": 12, "branch": "agent/issue-6-x"}

    with patch.object(orch, "get_agent") as get_agent, \
         patch.object(orch.github, "get_issue", return_value={"body": "이슈", "labels": ["stage/qa"]}), \
         patch.object(orch.github, "open_agent_pull", side_effect=[pr, None, None]), \
         patch.object(orch.github, "last_agent_pull", return_value=None), \
         patch.object(orch.github, "get_comments", side_effect=[[{"body": "## ✅ 배포를 마쳤어요\n\n병합"}], []]), \
         patch.object(orch, "_start_delivery") as watch, \
         patch.object(orch, "_start_after_merge") as finish, \
         patch.object(orch, "_move_stage", new=AsyncMock()) as move:
        await orch._execute_task(task)
        await orch._execute_task(task)
        await orch._execute_task(task)

    get_agent.assert_not_called()
    assert watch.call_args.args[2] == {"pr_number": 12, "branch": "agent/issue-6-x", "resumed": True}
    finish.assert_called_once_with("o/r", 6, "이슈", "", external=False, deployed=True)
    move.assert_awaited_once_with(task, "o/r", "development")


@pytest.mark.asyncio
async def test_kickoff_to_development_chain_continues():
    """착수에서 단계를 개발로 옮기면 개발이 이어서 실행된다"""
    orch = Orchestrator()
    agent = AsyncMock()
    task = Task(stage=Stage.KICKOFF, issue_number=8, repo_owner="o", repo_name="r")

    # 착수가 도는 동안 라벨이 개발로 바뀐다
    issue = {"body": "", "labels": ["stage/kickoff"]}
    agent.execute.side_effect = lambda _t: issue.update(labels=["stage/development"]) or {"status": "success", "data": None}
    with patch.object(orch, "get_agent", return_value=agent), \
         patch.object(orch.github, "get_issue", return_value=issue), \
         patch.object(orch, "process_stage", new=AsyncMock()) as process, \
         patch("websocket.manager.broadcast", new=AsyncMock()), \
         patch.object(orch.cache, "save"):
        await orch._execute_task(task)

    process.assert_awaited_once_with("development", 8, "o/r", chained=True)


@pytest.mark.asyncio
async def test_chain_stops_after_max_repeats():
    """같은 단계가 연쇄로 너무 많이 반복되면 멈추고 안내 코멘트를 남긴다"""
    from orchestrator import MAX_CHAIN_PER_STAGE
    orch = Orchestrator()

    with patch.object(orch.github, "add_comment") as comment:
        for _ in range(MAX_CHAIN_PER_STAGE):
            await orch.process_stage("development", 18, "o/r", chained=True)
            orch._queued_tasks.clear()
        comment.assert_not_called()
        await orch.process_stage("development", 18, "o/r", chained=True)

    comment.assert_called_once()
    # 사용자가 직접 옮기면 횟수가 지워져 다시 실행된다
    await orch.process_stage("development", 18, "o/r")
    assert not any(k.startswith("o/r#18:") for k in orch._chain_counts)


@pytest.mark.asyncio
async def test_agent_error_result_is_reported_on_the_issue():
    """에이전트가 오류를 돌려주면(권한 없음, PR 생성 실패 등) 이유를 이슈 코멘트로 남긴다"""
    orch = Orchestrator()
    agent = AsyncMock()
    agent.execute.return_value = {"status": "error", "message": "PR 생성 실패: 403 권한 없음"}
    task = Task(stage=Stage.DEVELOPMENT, issue_number=9, repo_owner="o", repo_name="r")

    with patch.object(orch, "get_agent", return_value=agent), \
         patch.object(orch.github, "add_comment") as comment, \
         patch.object(orch.github, "get_issue", return_value={"labels": ["stage/development"]}), \
         patch("websocket.manager.broadcast", new=AsyncMock()), \
         patch.object(orch.cache, "save"):
        await orch._execute_task(task)

    assert "PR 생성 실패: 403 권한 없음" in comment.call_args.args[2]


@pytest.mark.asyncio
async def test_agent_exception_is_reported_on_the_issue():
    orch = Orchestrator()
    agent = AsyncMock()
    agent.execute.side_effect = RuntimeError("LLM API 오류: Connection error.")
    task = Task(stage=Stage.DEVELOPMENT, issue_number=9, repo_owner="o", repo_name="r")

    with patch.object(orch, "get_agent", return_value=agent), \
         patch.object(orch.github, "get_issue", return_value={"body": "", "labels": ["stage/development"]}), \
         patch.object(orch.github, "add_comment") as comment, \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        with pytest.raises(RuntimeError):
            await orch._execute_task(task)

    assert "Connection error" in comment.call_args.args[2]
