"""복구 순찰: 서버 재시작·장애로 끊긴 작업을 사람이 칸을 옮기지 않아도 다시 시작하는지"""
import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest

import orchestrator as orch_module
from orchestrator import Orchestrator


def _issue(number, stage, body=""):
    return {"number": number, "labels": [f"stage/{stage}"], "body": body}


def _run_recover(orch, issues, llm="healthy", open_pr=None, approval=None, comments=None):
    """GitHub·LLM·승인 대기열을 흉내 내고 recover를 돌린다"""
    queue = Mock(get_approval_status=Mock(return_value=approval))
    return (
        patch.object(orch.github, "get_issues", return_value=issues),
        patch.object(orch.github, "open_agent_pull", return_value=open_pr),
        patch.object(orch.github, "get_comments", return_value=comments or []),
        patch("health.check_llm_connection", return_value={"status": llm}),
        patch("approval.get_approval_queue", return_value=queue),
        patch.object(orch, "process_stage", new=AsyncMock()),
        patch.object(orch, "_resume_delivery"),
        patch.object(orch, "_finish_after_merge", new=AsyncMock()),
        patch.object(orch.github, "replace_label_group"),
        patch.object(orch, "_broadcast_stage", new=AsyncMock()),
    )


async def _recover(orch, issues, **kw):
    patches = _run_recover(orch, issues, **kw)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5] as process, patches[6] as resume, \
            patches[7] as finish, patches[8] as relabel, patches[9]:
        restarted = await orch.recover(["o/r"])
        # 병합 뒤 처리는 백그라운드 작업이라 한 차례 양보해 실행되게 한다
        await asyncio.sleep(0)
    orch.last_finish = finish
    orch.last_relabel = relabel
    return restarted, process, resume


@pytest.mark.asyncio
async def test_restarts_interrupted_kickoff_and_pending():
    """끊긴 착수와 대기를 다시 시작한다. 옛 기획 및 디자인 라벨은 착수로 보고, 라벨은 단계 실행이 옮긴다"""
    orch = Orchestrator()
    restarted, process, _ = await _recover(orch, [_issue(1, "planning"), _issue(2, "pending"), _issue(3, "kickoff")])
    assert restarted == ["o/r#1:kickoff", "o/r#2:pending", "o/r#3:kickoff"]
    process.assert_any_await("planning", 1, "o/r")
    process.assert_any_await("pending", 2, "o/r")
    process.assert_any_await("kickoff", 3, "o/r")


@pytest.mark.asyncio
async def test_kickoff_waiting_for_answer_is_not_restarted():
    """대표의 답을 기다리는 착수 이슈는 다시 시작하지 않는다 (답이 오면 이어 간다)"""
    orch = Orchestrator()
    restarted, process, _ = await _recover(orch, [_issue(3, "kickoff")], approval={"status": "pending"})
    assert restarted == [] and not process.await_count


@pytest.mark.asyncio
async def test_stopped_issue_waits_for_the_boss():
    """멈춤 라벨이 붙은 이슈는 대표가 카드를 옮길 때까지 어느 칸에 있든 다시 시작하지 않는다"""
    orch = Orchestrator()
    pr = {"number": 13, "branch": "b", "url": "u"}
    stopped = [{**_issue(n, stage), "labels": [f"stage/{stage}", "status/stopped"]} for n, stage in ((1, "kickoff"), (2, "development"), (3, "qa"))]
    restarted, process, resume = await _recover(orch, stopped, open_pr=pr)
    assert restarted == [] and not process.await_count
    resume.assert_not_called()


@pytest.mark.asyncio
async def test_development_with_open_pr_resumes_watch_instead_of_rewriting():
    orch = Orchestrator()
    pr = {"number": 13, "branch": "agent/issue-10-x", "url": "u"}
    restarted, process, resume = await _recover(orch, [_issue(10, "development")], open_pr=pr)
    assert restarted == ["o/r#10:delivery"]
    resume.assert_called_once_with("o/r", 10, pr)
    process.assert_not_awaited()
    # PR이 이미 있으면 개발은 끝난 것: QA 칸으로 옮긴다
    orch.last_relabel.assert_called_once_with("o/r", 10, "stage/", "stage/qa")


@pytest.mark.asyncio
async def test_qa_with_open_pr_resumes_watch_without_relabel():
    orch = Orchestrator()
    pr = {"number": 13, "branch": "agent/issue-10-x", "url": "u"}
    restarted, process, resume = await _recover(orch, [_issue(10, "qa")], open_pr=pr)
    assert restarted == ["o/r#10:delivery"]
    resume.assert_called_once_with("o/r", 10, pr)
    orch.last_relabel.assert_not_called()


@pytest.mark.asyncio
async def test_qa_without_pr_reruns_the_stage():
    """QA 칸인데 PR이 없으면 그 단계를 다시 실행한다 (QA 실행이 병합됐으면 병합 뒤 처리로, 아니면 개발로 되돌린다)"""
    orch = Orchestrator()
    restarted, process, _ = await _recover(orch, [_issue(10, "qa")])
    assert restarted == ["o/r#10:qa"]
    process.assert_awaited_once_with("qa", 10, "o/r")


@pytest.mark.asyncio
async def test_old_deploy_label_with_open_pr_moves_to_qa():
    """옛 배포 라벨이 남은 이슈는 QA로 옮겨 PR 감시를 이어 간다"""
    orch = Orchestrator()
    pr = {"number": 13, "branch": "b", "url": "u"}
    restarted, _, resume = await _recover(orch, [_issue(10, "deploy")], open_pr=pr)
    assert restarted == ["o/r#10:delivery"]
    resume.assert_called_once_with("o/r", 10, pr)
    orch.last_relabel.assert_called_once_with("o/r", 10, "stage/", "stage/qa")


@pytest.mark.asyncio
async def test_held_pending_issue_is_not_restarted():
    """대표가 직접 대기로 옮겨 보류한 이슈는 복구 순찰이 다시 시작하지 않는다"""
    from task_types import HOLD_NOTE
    orch = Orchestrator()
    restarted, process, _ = await _recover(orch, [_issue(2, "pending")], comments=[{"body": HOLD_NOTE}])
    assert restarted == [] and not process.await_count


@pytest.mark.asyncio
async def test_development_without_pr_restarts_development():
    orch = Orchestrator()
    restarted, process, _ = await _recover(orch, [_issue(10, "development")])
    assert restarted == ["o/r#10:development"]
    process.assert_awaited_once_with("development", 10, "o/r")


@pytest.mark.asyncio
async def test_skips_active_issues_and_onboarding_parent():
    orch = Orchestrator()
    orch._current = {"repo": "o/r", "issue": 1, "stage": "planning"}
    # 온보딩 1번 이슈가 #2를 첫 이슈로 기다리고 있다
    onboarding_issue = _issue(3, "development", body="<!-- onboarding: 1 parent: 2 -->")
    with patch("onboarding.step_of", side_effect=lambda b: 1 if b and "onboarding" in b else 0), \
         patch("onboarding.parent_of", side_effect=lambda b: 2 if b and "onboarding" in b else 0):
        restarted, process, _ = await _recover(orch, [_issue(1, "planning"), _issue(2, "pending"), onboarding_issue])
    assert restarted == ["o/r#3:development"]


@pytest.mark.asyncio
async def test_llm_down_defers_llm_stages_but_still_resumes_pr_watch():
    orch = Orchestrator()
    pr = {"number": 13, "branch": "b", "url": "u"}
    restarted, process, resume = await _recover(orch, [_issue(1, "planning"), _issue(10, "development")], llm="unhealthy", open_pr=pr)
    assert restarted == ["o/r#10:delivery"]
    process.assert_not_awaited()


@pytest.mark.asyncio
async def test_gives_up_after_max_attempts_and_warns_once():
    orch = Orchestrator()
    with patch.object(orch, "_warn_give_up", new=AsyncMock()) as warn:
        for _ in range(orch_module.MAX_RECOVERY_ATTEMPTS + 2):
            await _recover(orch, [_issue(1, "kickoff")])
    assert orch._recovery_attempts["o/r#1:kickoff"] == orch_module.MAX_RECOVERY_ATTEMPTS
    warn.assert_called_once_with("o/r", 1, "kickoff")


@pytest.mark.asyncio
async def test_resumed_delivery_says_it_is_continuing():
    orch = Orchestrator()
    from orchestrator import Stage, Task
    task = Task(stage=Stage.DEVELOPMENT, issue_number=10, repo_owner="o", repo_name="r")

    async def fake_run(self, *a, **k):
        from delivery import DeliveryResult
        return DeliveryResult(False, "CI 실패")

    with patch.object(orch, "get_agent", return_value=Mock(fix_pull_request=AsyncMock())), \
         patch("delivery.DeliveryPipeline.run", new=fake_run), \
         patch.object(orch.github, "add_comment") as comment, \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch._deliver(task, "o/r", {"pr_number": 13, "branch": "b", "resumed": True})

    first = comment.call_args_list[0].args[2]
    assert "이어서" in first


@pytest.mark.asyncio
async def test_development_agent_reuses_open_pr_without_calling_llm():
    from agents.development import DevelopmentAgent
    gh = Mock()
    gh.get_issue = Mock(return_value={"title": "t", "body": "", "labels": []})
    gh.open_agent_pull = Mock(return_value={"number": 13, "branch": "agent/issue-10-t-1", "url": "u"})
    llm = Mock(chat=AsyncMock())
    result = await DevelopmentAgent(llm, gh).execute({"repo": "o/r", "issue_number": 10})
    assert result["status"] == "success"
    assert result["data"]["pr_number"] == 13 and result["data"]["resumed"]
    llm.chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_merged_but_not_moved_goes_to_next_stage_without_redeveloping():
    orch = Orchestrator()
    comments = [{"user": "bot", "body": "## ✅ 배포 완료\n\nPR #13 병합"}]
    restarted, process, _ = await _recover(orch, [_issue(10, "development")], comments=comments)
    assert restarted == ["o/r#10:after-merge"]
    process.assert_not_awaited()
    orch.last_finish.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_pr_watch_is_not_resumed_forever():
    orch = Orchestrator()
    pr = {"number": 13, "branch": "b", "url": "u"}
    with patch.object(orch, "_warn_give_up", new=AsyncMock()):
        counts = [len((await _recover(orch, [_issue(10, "development")], open_pr=pr))[0]) for _ in range(5)]
    assert counts == [1, 1, 1, 0, 0]


@pytest.mark.asyncio
async def test_queued_issue_is_not_restarted_twice():
    orch = Orchestrator()
    orch._queued_tasks.add("o/r:planning:1")
    restarted, process, _ = await _recover(orch, [_issue(1, "planning")])
    assert restarted == [] and not process.await_count


@pytest.mark.asyncio
async def test_after_merge_runs_in_background_marked_active_and_not_twice():
    """병합 뒤 처리(자동 QA 최대 20분)가 순찰을 붙잡지 않고, 도는 동안 다음 순찰이 다시 시작하지 않는다"""
    import asyncio
    orch = Orchestrator()
    gate = asyncio.Event()

    async def slow_finish(*a):
        await gate.wait()

    comments = [{"user": "bot", "body": "## ✅ 배포 완료\n\nPR #13 병합"}]
    issues = [_issue(10, "development")]
    patches = _run_recover(orch, issues, comments=comments)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], \
         patch.object(orch, "_finish_after_merge", side_effect=slow_finish):
        first = await asyncio.wait_for(orch.recover(["o/r"]), 1)
        second = await orch.recover(["o/r"])
        gate.set()
    assert first == ["o/r#10:after-merge"] and second == []


@pytest.mark.asyncio
async def test_restart_during_auto_qa_resumes_after_merge_not_development():
    """자동 QA를 기다리다 서버가 다시 켜져도 개발을 처음부터 다시 하지 않고 병합 뒤 처리를 이어 간다"""
    orch = Orchestrator()
    comments = [{"user": "bot", "body": "## ✅ 배포 완료"}, {"user": "bot", "body": "🔎 **자동 QA**: 병합된 기본 브랜치의 CI를 확인합니다."}]
    restarted, process, _ = await _recover(orch, [_issue(10, "development")], comments=comments)
    assert restarted == ["o/r#10:after-merge"]
    process.assert_not_awaited()


@pytest.mark.asyncio
async def test_plan_item_development_waits_for_earlier_item():
    """앞 차례 작업이 열려 있으면, 개발 칸에 있는 뒤 차례 작업은 다시 시작하지 않는다 (코드는 한 번에 하나씩)"""
    orch = Orchestrator()
    earlier = _issue(7, "development", "<!-- plan-item: parent=1 order=1 -->")
    later = _issue(8, "development", "<!-- plan-item: parent=1 order=2 -->")
    restarted, process, _ = await _recover(orch, [earlier, later])
    assert restarted == ["o/r#7:development"]
    assert all(call.args[1] != 8 for call in process.await_args_list)
