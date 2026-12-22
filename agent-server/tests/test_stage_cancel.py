"""대표가 카드를 종료로 옮기면 진행 중인 개발·줄 선 작업·PR 감시·자동 QA가 그 이슈를 되살리지 않는다"""
import asyncio

import pytest
from unittest.mock import AsyncMock, Mock, patch

from delivery import DeliveryPipeline
from orchestrator import Orchestrator, Stage, Task

CLOSED = {"title": "작업", "body": "", "labels": ["stage/closed"], "state": "closed"}


@pytest.fixture(autouse=True)
def fast_timing(monkeypatch):
    monkeypatch.setenv("DELIVERY_POLL_SECONDS", "0")
    monkeypatch.setenv("DELIVERY_CI_GRACE_SECONDS", "0")
    monkeypatch.setenv("DELIVERY_REVIEW_TIMEOUT_SECONDS", "5")
    monkeypatch.setenv("DELIVERY_CI_TIMEOUT_SECONDS", "5")
    monkeypatch.setenv("DELIVERY_MAX_FIX_ROUNDS", "2")


def _task(stage=Stage.DEVELOPMENT, number=3):
    return Task(stage=stage, issue_number=number, repo_owner="o", repo_name="r")


@pytest.mark.asyncio
async def test_종료하면_줄_선_작업과_PR_감시를_거둔다():
    orch = Orchestrator()
    for t in (_task(Stage.KICKOFF, 3), _task(Stage.DEVELOPMENT, 4)):
        orch._queued_tasks.add(t.key())
        await orch.task_queue.put(t)
    watch = asyncio.create_task(asyncio.sleep(60))
    orch._deliveries["o/r#3"] = watch
    orch._recovery_attempts["o/r#3:development"] = 2
    orch._blocked_since["o/r:development:3"] = 1.0

    orch.forget_issue("o/r", 3)
    await asyncio.sleep(0)

    assert [t.issue_number for t in orch.task_queue._items] == [4]
    assert orch._queued_tasks == {"o/r:development:4"}
    assert watch.cancelled()
    assert not orch._recovery_attempts and not orch._blocked_since


@pytest.mark.asyncio
async def test_닫힌_이슈의_줄_선_작업은_라벨을_되돌리지_않는다():
    """줄에 남은 작업이 종료 이슈의 라벨을 착수로 되돌렸다"""
    orch = Orchestrator()
    orch.github = Mock(get_issue=Mock(return_value=CLOSED))
    with patch.object(orch, "process_stage", new=AsyncMock()) as process:
        await orch._execute_task(_task(Stage.PENDING))
    orch.github.replace_label_group.assert_not_called()
    process.assert_not_awaited()


@pytest.mark.asyncio
async def test_개발_중에_종료되면_PR을_올렸어도_QA로_옮기지_않는다():
    orch = Orchestrator()
    agent = AsyncMock()
    agent.execute.return_value = {"status": "success", "data": {"pr_number": 7, "branch": "agent/x"}}
    states = [{"title": "작업", "body": "", "labels": ["stage/development"], "state": "open"}, CLOSED]
    orch.github = Mock(get_issue=Mock(side_effect=lambda *a: states.pop(0) if len(states) > 1 else states[0]),
                       get_comments=Mock(return_value=[{"body": "## 📋 기획서\n\n목표"}]))
    with patch.object(orch, "get_agent", return_value=agent), \
         patch.object(orch, "_start_delivery") as start, \
         patch.object(orch, "_handle_inspection_start", new=AsyncMock(return_value=False)), \
         patch.object(orch, "_plan_item_turn_now", new=AsyncMock(return_value=True)), \
         patch.object(orch, "_needs_kickoff", new=AsyncMock(return_value=False)), \
         patch.object(orch, "_is_project_plan", new=AsyncMock(return_value=False)), \
         patch("websocket.manager.broadcast", new=AsyncMock()), \
         patch.object(orch.cache, "save"):
        await orch._execute_task(_task())
    start.assert_not_called()
    orch.github.replace_label_group.assert_not_called()


@pytest.mark.asyncio
async def test_개발자는_이슈가_종료되면_PR을_만들지_않는다():
    from agents.development import DevelopmentAgent
    gh = Mock()
    states = [{"title": "작업", "body": "", "labels": ["stage/development"], "state": "open"}, CLOSED]
    gh.get_issue = Mock(side_effect=lambda *a: states.pop(0) if len(states) > 1 else states[0])
    gh.get_comments = Mock(return_value=[])
    gh.open_agent_pull = Mock(return_value=None)
    llm = Mock(chat=AsyncMock(return_value="===FILE: a.py===\nx\n===END_FILE==="))
    agent = DevelopmentAgent(llm, gh)
    agent._overview_for = lambda *a: ""
    with patch.object(agent, "_publish", return_value=["a.py"]):
        result = await agent.execute({"issue_number": 3, "repo": "o/r"})
    gh.create_pr.assert_not_called()
    assert result["status"] != "success"


@pytest.mark.asyncio
async def test_PR_감시는_종료된_이슈를_라벨만_보고_이어_가지_않는다():
    orch = Orchestrator()
    seen = {}

    class FakePipeline:
        def __init__(self, github, fixer, progress, is_active, **k):
            seen["is_active"] = is_active

        async def run(self, *a, **k):
            from delivery import DeliveryResult
            return DeliveryResult(False, "x", aborted=True)

    issue = {"title": "작업", "body": "", "labels": ["stage/qa"], "state": "closed"}
    with patch.object(orch, "get_agent", return_value=Mock(fix_pull_request=AsyncMock())), \
         patch("delivery.DeliveryPipeline", FakePipeline), \
         patch.object(orch.github, "add_comment"), \
         patch.object(orch.github, "read_file", return_value=""), \
         patch.object(orch.github, "get_issue", return_value=issue), \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch._deliver(_task(), "o/r", {"pr_number": 7, "branch": "agent/x"})
        assert await seen["is_active"]() is False


def _gh(ci):
    gh = Mock()
    gh.get_pr_info = Mock(return_value={"head_sha": "abc", "branch": "b", "state": "open", "merged": False, "mergeable": True})
    gh.get_ci_status = Mock(return_value=ci)
    gh.get_review_feedback = Mock(return_value=[])
    gh.squash_merge_pr = Mock(return_value={"merged": True, "message": "ok", "sha": "merge123"})
    gh.rerun_failed_ci = Mock(return_value=False)
    return gh


@pytest.mark.asyncio
async def test_CI를_기다리는_사이_종료되면_병합하지_않는다():
    gh = _gh({"ci": "success", "failures": []})
    # 반복 맨 위에서는 활성, CI를 기다린 뒤에는 종료
    active = AsyncMock(side_effect=[True, False])
    result = await DeliveryPipeline(gh, AsyncMock(return_value=True), sleep=AsyncMock(), is_active=active,
                                    use_review=False).run("o/r", 3, 7, "b")
    assert result.aborted and not result.merged
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_CI를_기다리는_사이_종료되면_고치지_않는다():
    gh = _gh({"ci": "failure", "failures": ["error TS1: x"]})
    fixer = AsyncMock(return_value=True)
    active = AsyncMock(side_effect=[True, False])
    result = await DeliveryPipeline(gh, fixer, sleep=AsyncMock(), is_active=active, use_review=False).run("o/r", 3, 7, "b")
    assert result.aborted
    fixer.assert_not_awaited()


@pytest.mark.asyncio
async def test_병합_결과에_병합_커밋을_담는다():
    gh = _gh({"ci": "success", "failures": []})
    result = await DeliveryPipeline(gh, AsyncMock(return_value=True), sleep=AsyncMock(), use_review=False).run("o/r", 3, 7, "b")
    assert result.merged and result.merge_sha == "merge123"


@pytest.mark.asyncio
async def test_자동_QA는_병합_커밋의_CI만_본다():
    import auto_qa
    gh = Mock(branch_head_sha=Mock(return_value="later999"), get_ci_status=Mock(return_value={"ci": "success"}))
    passed, _ = await auto_qa.verify(gh, "o/r", sleep=AsyncMock(), sha="merge123")
    assert passed is True
    gh.get_ci_status.assert_called_once_with("o/r", "merge123")
    gh.branch_head_sha.assert_not_called()


@pytest.mark.asyncio
async def test_병합_뒤_자동_QA에_병합_커밋을_넘긴다():
    orch = Orchestrator()
    with patch.object(orch, "_release_after_merge", new=AsyncMock(return_value="")), \
         patch.object(orch.github, "add_comment"), \
         patch.object(orch.github, "get_issue", return_value={"body": "일반 이슈", "labels": [], "state": "open"}), \
         patch.object(orch, "_run_auto_qa", new=AsyncMock()) as run:
        await orch._after_merge("o/r", 3, "병합했어요", "merge123")
    run.assert_awaited_once_with("o/r", 3, "merge123")


@pytest.mark.asyncio
async def test_자동_QA가_실패해도_종료된_이슈는_되살리지_않는다():
    orch = Orchestrator()
    with patch.object(orch.github, "add_comment"), \
         patch.object(orch.github, "get_ci_status", return_value={"ci": "failure", "failures": ["x"]}), \
         patch.object(orch.github, "get_comments", return_value=[]), \
         patch.object(orch.github, "get_issue", return_value=CLOSED), \
         patch.object(orch.github, "replace_label_group") as replace, \
         patch.object(orch, "process_stage", new=AsyncMock()) as process, \
         patch.object(orch, "_stop_for_boss", new=AsyncMock()) as stop, \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch._run_auto_qa("o/r", 3, "merge123")
    replace.assert_not_called()
    process.assert_not_awaited()
    stop.assert_not_awaited()


@pytest.mark.asyncio
async def test_백그라운드_작업의_예외를_로그로_남긴다():
    import task_types

    async def boom():
        raise RuntimeError("터짐")

    with patch.object(task_types.logger, "warning") as warn:
        job = task_types.spawn(boom())
        assert job in task_types._background
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    assert job not in task_types._background
    assert "터짐" in str(warn.call_args)
