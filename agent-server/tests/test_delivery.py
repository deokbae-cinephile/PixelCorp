"""QA 단계의 PR 감시(delivery.py)와 오케스트레이터 연결 테스트"""
import pytest
from unittest.mock import AsyncMock, Mock, patch

from delivery import DeliveryPipeline
from orchestrator import Orchestrator, Stage, Task


@pytest.fixture(autouse=True)
def fast_timing(monkeypatch):
    """실제로 기다리지 않도록 시간 설정을 거의 0으로"""
    monkeypatch.setenv("DELIVERY_POLL_SECONDS", "0")
    monkeypatch.setenv("DELIVERY_CI_GRACE_SECONDS", "0")
    monkeypatch.setenv("DELIVERY_REVIEW_GRACE_SECONDS", "0")
    monkeypatch.setenv("DELIVERY_REVIEW_TIMEOUT_SECONDS", "5")
    monkeypatch.setenv("DELIVERY_CI_TIMEOUT_SECONDS", "5")
    monkeypatch.setenv("DELIVERY_MAX_FIX_ROUNDS", "2")


def make_github(ci_states, feedback_rounds=None, merge=None, review=(False, True)):
    """ci_states: 라운드마다 get_ci_status가 돌려줄 값 목록 (하나씩 소진, 마지막 값은 반복)"""
    gh = Mock()
    gh.get_pr_info = Mock(return_value={"head_sha": "abc", "branch": "b", "state": "open", "merged": False, "mergeable": True})
    states = list(ci_states)
    gh.get_ci_status = Mock(side_effect=lambda repo, sha: states.pop(0) if len(states) > 1 else states[0])
    fb = list(feedback_rounds or [[]])
    gh.get_review_feedback = Mock(side_effect=lambda *a, **k: fb.pop(0) if len(fb) > 1 else fb[0])
    gh.squash_merge_pr = Mock(return_value=merge or {"merged": True, "message": "ok"})
    # 기본은 워크플로가 없는 저장소 (CI 없음 테스트가 CI 추가 요청을 확인한다)
    gh.has_workflows = Mock(return_value=False)
    gh.update_pr_branch = Mock(return_value=True)
    # review: 리뷰가 왔는지 물을 때마다 돌려줄 값 (마지막 값은 반복). 기본은 "요청 전에는 없고, 요청하면 온다"
    arrived = list(review)
    gh.review_arrived = Mock(side_effect=lambda *a, **k: arrived.pop(0) if len(arrived) > 1 else arrived[0])
    gh.commit_time = Mock(return_value="2026-12-18T00:00:00+00:00")
    # 기본은 CodeRabbit 한도 안내가 없음
    gh.review_limit_minutes = Mock(return_value=None)
    # 기본은 아직 리뷰를 받은 적 없는 PR
    gh.pr_reviewed = Mock(return_value=False)
    # 기본은 리뷰가 진행 중이 아니고, 다시 돌릴 실패한 CI 실행도 없음
    gh.review_in_progress = Mock(return_value=False)
    gh.rerun_failed_ci = Mock(return_value=False)
    return gh


OK = {"ci": "success", "review": "done", "failures": []}
FAIL = {"ci": "failure", "review": "done", "failures": ["test: 1 failed"]}


def pipeline(gh, fixer=None, **kw):
    return DeliveryPipeline(gh, fixer or AsyncMock(return_value=True), sleep=AsyncMock(), **kw)


@pytest.mark.asyncio
async def test_merges_when_ci_passes_and_no_review_comments():
    gh = make_github([OK])
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert result.merged and result.fix_rounds == 0
    fixer.assert_not_called()
    gh.squash_merge_pr.assert_called_once_with("o/r", 10)


@pytest.mark.asyncio
async def test_fixes_ci_failure_then_merges():
    gh = make_github([FAIL, OK])
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert result.merged and result.fix_rounds == 1
    fixer.assert_awaited_once_with("o/r", "b", 1, ["test: 1 failed"], [])


@pytest.mark.asyncio
async def test_applies_coderabbit_feedback_once_and_does_not_repeat_it():
    comment = {"id": 5, "path": "a.py", "line": 3, "body": "None 처리 필요"}
    gh = make_github([OK, OK], feedback_rounds=[[comment], []])
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert result.merged
    assert fixer.await_args.args[4] == [comment]
    # 두 번째 조회에는 이미 본 코멘트 id가 제외 목록으로 전달된다
    assert 5 in gh.get_review_feedback.call_args_list[1].args[3]


@pytest.mark.asyncio
async def test_stops_after_max_fix_rounds():
    gh = make_github([FAIL])
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert not result.merged
    assert fixer.await_count == 2  # DELIVERY_MAX_FIX_ROUNDS=2
    assert "멈췄어요" in result.message
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_stops_when_fixer_fails():
    gh = make_github([FAIL])
    result = await pipeline(gh, AsyncMock(return_value=False)).run("o/r", 1, 10, "b")
    assert not result.merged and "푸시하지 못했어요" in result.message
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_ci_timeout_does_not_merge(monkeypatch):
    monkeypatch.setenv("DELIVERY_CI_TIMEOUT_SECONDS", "0")
    gh = make_github([{"ci": "pending", "review": "pending", "failures": []}])
    result = await pipeline(gh).run("o/r", 1, 10, "b")
    assert not result.merged and "제한 시간" in result.message
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_waits_for_checks_to_appear_before_treating_as_no_ci(monkeypatch):
    """PR을 올린 직후 검사가 안 보여도 바로 '검사 없음'으로 보고 병합하지 않는다"""
    monkeypatch.setenv("DELIVERY_CI_GRACE_SECONDS", "3600")
    monkeypatch.setenv("DELIVERY_CI_TIMEOUT_SECONDS", "0")
    gh = make_github([{"ci": "none", "review": "none", "failures": []}])
    result = await pipeline(gh).run("o/r", 1, 10, "b")
    assert not result.merged
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_aborts_quietly_when_issue_left_the_stage():
    gh = make_github([OK])
    result = await pipeline(gh, is_active=AsyncMock(return_value=False)).run("o/r", 1, 10, "b")
    assert result.aborted and not result.merged
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_reports_merge_failure():
    gh = make_github([OK], merge={"merged": False, "message": "충돌 등으로 병합할 수 없습니다"})
    result = await pipeline(gh).run("o/r", 1, 10, "b")
    assert not result.merged and "충돌" in result.message


# ---- 오케스트레이터 연결 ----

@pytest.mark.asyncio
async def test_development_success_with_pr_starts_delivery_instead_of_chaining():
    orch = Orchestrator()
    agent = AsyncMock()
    agent.execute.return_value = {"status": "success", "data": {"pr_number": 7, "branch": "agent/x"}}
    task = Task(stage=Stage.DEVELOPMENT, issue_number=3, repo_owner="o", repo_name="r")

    orch.github = Mock(get_issue=Mock(return_value={"title": "작업", "body": "", "labels": ["stage/development"]}),
                       get_comments=Mock(return_value=[{"body": "## 📋 기획서\n\n목표"}]))
    with patch.object(orch, "get_agent", return_value=agent), \
         patch.object(orch, "_start_delivery") as start, \
         patch.object(orch, "_advance", new=AsyncMock()) as advance, \
         patch("websocket.manager.broadcast", new=AsyncMock()), \
         patch.object(orch.cache, "save"):
        await orch._execute_task(task)

    start.assert_called_once()
    advance.assert_not_called()
    # PR을 올리면 단계를 QA로 옮긴다 (개발은 PR까지, QA는 CI·리뷰·병합)
    orch.github.replace_label_group.assert_called_once_with("o/r", 3, "stage/", "stage/qa")


@pytest.mark.asyncio
async def test_merged_high_priority_issue_closes_when_auto_qa_passes():
    """중요도 높음도 대표 대신 자동 QA(병합 뒤 기본 브랜치 CI)가 확인해 통과하면 종료한다"""
    orch = Orchestrator()
    task = Task(stage=Stage.DEVELOPMENT, issue_number=3, repo_owner="o", repo_name="r")
    fake_agent = Mock(fix_pull_request=AsyncMock())

    async def fake_run(self, *a, **k):
        from delivery import DeliveryResult
        return DeliveryResult(True, "병합했습니다")

    with patch.object(orch, "get_agent", return_value=fake_agent), \
         patch("delivery.DeliveryPipeline.run", new=fake_run), \
         patch.object(orch.github, "add_comment") as comment, \
         patch.object(orch.github, "get_issue", return_value={"labels": ["stage/development", "priority/높음"]}), \
         patch.object(orch.github, "branch_head_sha", return_value="abcdef1234"), \
         patch.object(orch.github, "get_ci_status", return_value={"ci": "success", "failures": []}), \
         patch.object(orch.github, "replace_label_group") as replace, \
         patch.object(orch.github, "set_issue_state") as set_state, \
         patch.object(orch, "process_stage", new=AsyncMock()) as process, \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch._deliver(task, "o/r", {"pr_number": 7, "branch": "agent/x"})

    replace.assert_called_once_with("o/r", 3, "stage/", "stage/closed")
    set_state.assert_called_once_with("o/r", 3, "closed")
    process.assert_not_awaited()
    assert "자동 QA를 통과했어요" in comment.call_args.args[2]


@pytest.mark.asyncio
async def test_failed_delivery_comments_and_keeps_stage():
    orch = Orchestrator()
    task = Task(stage=Stage.DEVELOPMENT, issue_number=3, repo_owner="o", repo_name="r")
    fake_agent = Mock(fix_pull_request=AsyncMock())

    async def fake_run(self, *a, **k):
        from delivery import DeliveryResult
        return DeliveryResult(False, "CI 실패가 남았습니다")

    with patch.object(orch, "get_agent", return_value=fake_agent), \
         patch("delivery.DeliveryPipeline.run", new=fake_run), \
         patch.object(orch.github, "add_comment") as comment, \
         patch.object(orch.github, "add_label") as label, \
         patch.object(orch.github, "get_issue", return_value={"labels": ["stage/qa"]}), \
         patch.object(orch.github, "replace_label_group") as replace, \
         patch.object(orch, "process_stage", new=AsyncMock()) as process, \
         patch("mac_notify.notify"), \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch._deliver(task, "o/r", {"pr_number": 7, "branch": "agent/x"})

    replace.assert_not_called()
    process.assert_not_awaited()
    # v4.0.0부터 QA는 개발 안의 PR 감시이고 착수 칸은 기획이다
    body = comment.call_args_list[-1].args[2]
    assert "PR 감시를 멈췄어요" in body and "기획으로" in body and "QA" not in body and "착수" not in body
    # 카드에 "멈춤"으로 보이고 복구 순찰이 다시 시작하지 않게 라벨을 붙인다
    label.assert_called_once_with("o/r", 3, "status/stopped")


# ---- GitHubClient: CI·리뷰 요약 로직 (PyGithub 객체를 흉내 내서 검증) ----

def _client_with(runs=(), statuses=(), comments=()):
    from git_client.client import GitHubClient
    gh = GitHubClient()
    commit = Mock()
    commit.get_check_runs.return_value = list(runs)
    commit.get_combined_status.return_value = Mock(statuses=list(statuses))
    pr = Mock()
    pr.get_review_comments.return_value = list(comments)
    repo = Mock()
    repo.get_commit.return_value = commit
    repo.get_pull.return_value = pr
    gh.client = Mock()
    gh.client.get_repo.return_value = repo
    return gh


def _run(name, status="completed", conclusion="success", title="", summary=""):
    run = Mock(status=status, conclusion=conclusion, output=Mock(title=title, summary=summary))
    run.name = name  # Mock(name=...)은 목 자신의 이름이라 속성으로 따로 지정한다
    return run


def test_ci_status_success_failure_pending_and_none():
    assert _client_with().get_ci_status("o/r", "s")["ci"] == "none"
    assert _client_with(runs=[_run("test")]).get_ci_status("o/r", "s")["ci"] == "success"
    assert _client_with(runs=[_run("test", status="in_progress", conclusion=None)]).get_ci_status("o/r", "s")["ci"] == "pending"

    failed = _client_with(runs=[_run("test"), _run("build", conclusion="failure", title="빌드 실패", summary="오류 3개")]).get_ci_status("o/r", "s")
    assert failed["ci"] == "failure"
    assert "build" in failed["failures"][0] and "오류 3개" in failed["failures"][0]


def test_취소된_CI는_실패가_아니라_따로_구분한다():
    """새 저장소 CI의 cancel-in-progress: 뒤이은 main 푸시가 병합 커밋 CI를 취소했는데 실패로 보고 재작업했다"""
    st = _client_with(runs=[_run("test"), _run("build", conclusion="cancelled")]).get_ci_status("o/r", "s")
    assert st["ci"] == "cancelled" and st["failures"] == []
    # 진짜 실패가 함께 있으면 실패다
    st = _client_with(runs=[_run("build", conclusion="cancelled"), _run("test", conclusion="failure")]).get_ci_status("o/r", "s")
    assert st["ci"] == "failure"


@pytest.mark.asyncio
async def test_병합_커밋_CI가_취소되면_기본_브랜치_최신_커밋_CI로_다시_확인한다(monkeypatch):
    import auto_qa
    # 고치기 전에는 취소를 대기로 보고 제한 시간까지 돌았다
    monkeypatch.setenv("AUTO_QA_TIMEOUT_SECONDS", "1")
    states = {"merge123": {"ci": "cancelled", "failures": []}, "later999": {"ci": "success", "failures": []}}
    gh = Mock(branch_head_sha=Mock(return_value="later999"), get_ci_status=Mock(side_effect=lambda repo, sha: states[sha]))
    passed, detail = await auto_qa.verify(gh, "o/r", sleep=AsyncMock(), sha="merge123")
    assert passed is True and "later99" in detail


@pytest.mark.asyncio
async def test_최신_커밋_CI도_취소됐으면_판단하지_않는다(monkeypatch):
    import auto_qa
    # 고치기 전에는 취소를 대기로 보고 제한 시간까지 돌았다
    monkeypatch.setenv("AUTO_QA_TIMEOUT_SECONDS", "1")
    gh = Mock(branch_head_sha=Mock(return_value="merge123"), get_ci_status=Mock(return_value={"ci": "cancelled", "failures": []}))
    passed, _ = await auto_qa.verify(gh, "o/r", sleep=AsyncMock(), sha="merge123")
    assert passed is None


def test_dependabot_update_job_is_not_counted_as_ci():
    """기본 브랜치의 Dependabot 업데이트 작업(검사 이름 Dependabot) 실패는 프로젝트 CI 실패가 아니다"""
    st = _client_with(runs=[_run("test"), _run("Dependabot", conclusion="failure")]).get_ci_status("o/r", "s")
    assert st["ci"] == "success" and st["failures"] == []
    # Dependabot 작업만 있으면 CI가 없는 것과 같다
    assert _client_with(runs=[_run("Dependabot", conclusion="failure")]).get_ci_status("o/r", "s")["ci"] == "none"


def test_coderabbit_check_is_tracked_separately_from_ci():
    """CodeRabbit 검사는 CI 성공 여부에 섞이지 않고 리뷰 진행 상태로만 본다"""
    st = _client_with(runs=[_run("test"), _run("CodeRabbit", status="in_progress", conclusion=None)]).get_ci_status("o/r", "s")
    assert st["ci"] == "success" and st["review"] == "pending"
    st = _client_with(runs=[_run("test"), _run("CodeRabbit")]).get_ci_status("o/r", "s")
    assert st["review"] == "done"
    st = _client_with(runs=[_run("test")]).get_ci_status("o/r", "s")
    assert st["review"] == "none"


def test_commit_statuses_are_included():
    status = Mock(state="failure", description="실패", **{"context": "ci/legacy"})
    st = _client_with(statuses=[status]).get_ci_status("o/r", "s")
    assert st["ci"] == "failure" and "ci/legacy" in st["failures"][0]


def test_review_feedback_keeps_only_new_coderabbit_inline_comments():
    def comment(cid, login, body="수정 필요"):
        # PyGithub 2.5의 PullRequestComment에는 line 속성이 없다 (원본 응답 raw_data에만 있다)
        return Mock(spec=["id", "path", "body", "user", "raw_data", "position", "original_position"],
                    id=cid, path="a.py", body=body, user=Mock(login=login), raw_data={"line": 3, "original_line": 3})
    gh = _client_with(comments=[comment(1, "coderabbitai[bot]"), comment(2, "someone"), comment(3, "coderabbitai[bot]")])
    result = gh.get_review_feedback("o/r", 5, exclude_ids={3})
    assert [c["id"] for c in result] == [1]
    assert result[0]["line"] == 3


# ---- CI가 없는 저장소: 병합하지 않고 CI부터 만든다 ----

NO_CI = {"ci": "none", "review": "none", "failures": []}


@pytest.mark.asyncio
async def test_no_ci_repo_is_not_merged_but_gets_ci_workflow_first():
    from delivery import NO_CI_MARKER
    gh = make_github([NO_CI, OK])  # 첫 라운드엔 CI 없음, CI를 추가한 뒤엔 통과
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")

    fixer.assert_awaited_once()
    assert fixer.await_args.args[3][0].startswith(NO_CI_MARKER)
    assert result.merged  # CI가 생기고 통과한 뒤에야 병합


@pytest.mark.asyncio
async def test_no_ci_even_after_adding_workflow_stops_without_merge():
    gh = make_github([NO_CI])  # 계속 CI 없음
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert not result.merged and "검사가 나타나지 않아" in result.message
    assert fixer.await_count == 1
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_no_ci_stops_when_workflow_could_not_be_pushed():
    gh = make_github([NO_CI])
    result = await pipeline(gh, AsyncMock(return_value=False)).run("o/r", 1, 10, "b")
    assert not result.merged and "CI 워크플로" in result.message
    gh.squash_merge_pr.assert_not_called()



@pytest.mark.asyncio
async def test_보통_중요도도_병합_뒤_기본_브랜치_CI를_확인한다():
    """wavve-copy #14: 보통 이슈를 병합으로 바로 끝내 main CI 실패를 놓쳤고, 다음 PR(#15)이 그 실패까지 떠안았다 (2026-12-19 대표 결정: 모든 작업 확인)"""
    orch = Orchestrator()
    with patch.object(orch.github, "get_issue", return_value={"labels": ["stage/development", "priority/보통"]}), \
         patch.object(orch, "_run_auto_qa", new=AsyncMock()) as auto_qa, \
         patch.object(orch, "_close_without_qa", new=AsyncMock()) as close:
        await orch._finish_after_merge("o/r", 3, "일반 이슈")

    auto_qa.assert_awaited_once_with("o/r", 3, "")
    close.assert_not_awaited()


@pytest.mark.asyncio
async def test_merges_when_only_review_comments_remain_after_max_rounds():
    """CI가 통과했고 남은 것이 CodeRabbit 지적뿐이면 한도 뒤에는 병합한다 (지적이 끝없이 나와 대표를 부르지 않게. CI가 안전장치)"""
    comment = {"id": 1, "path": "a.py", "line": 1, "body": "nit"}
    gh = make_github([OK], feedback_rounds=[[comment], [{**comment, "id": 2}], [{**comment, "id": 3}]])
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert result.merged and fixer.await_count == 2
    assert "남은 리뷰 지적 1건" in result.message
    gh.squash_merge_pr.assert_called_once_with("o/r", 10)



def _auto_qa_patches(orch, ci, comments=()):
    return (
        patch.object(orch.github, "add_comment"),
        patch.object(orch.github, "branch_head_sha", return_value="abcdef1234"),
        patch.object(orch.github, "get_ci_status", return_value=ci),
        patch.object(orch.github, "get_comments", return_value=list(comments)),
        patch.object(orch.github, "replace_label_group"),
        patch.object(orch, "process_stage", new=AsyncMock()),
        patch.object(orch, "_stop_for_boss", new=AsyncMock()),
        patch("websocket.manager.broadcast", new=AsyncMock()),
    )


@pytest.mark.asyncio
async def test_자동_QA가_실패하면_기획부터_다시_하지_않고_개발자가_고친_PR을_감시한다():
    """2026-12-22 대표 결정: 대기로 돌려 기획부터 다시 하지 않고, 실패 내용으로 개발자가 고치기만 한다"""
    import auto_qa
    orch = Orchestrator()
    fix = AsyncMock(return_value={"status": "success", "data": {"pr_number": 12, "branch": "agent/issue-3-fix"}})
    p = _auto_qa_patches(orch, {"ci": "failure", "failures": ["test: 2 failed"]})
    with p[0] as comment, p[1], p[2], p[3], p[4] as replace, p[5] as process, p[6] as stop, p[7], \
         patch.object(orch.github, "get_issue", return_value={"state": "open", "labels": ["stage/qa"]}), \
         patch("agents.development.DevelopmentAgent.fix_main_ci", fix, create=True), \
         patch.object(orch, "_deliver", new=AsyncMock()) as deliver:
        await orch._run_auto_qa("o/r", 3)
    process.assert_not_awaited()
    stop.assert_not_awaited()
    assert fix.await_args.args == ("o/r", 3, ["test: 2 failed"])
    replace.assert_called_once_with("o/r", 3, "stage/", "stage/qa")
    assert deliver.await_args.args[1:] == ("o/r", {"pr_number": 12, "branch": "agent/issue-3-fix"})
    # 한도를 세는 표식을 남긴다
    assert auto_qa.rework_count([{"body": c.args[2]} for c in comment.call_args_list]) == 1


@pytest.mark.asyncio
async def test_자동_QA_실패를_고치지_못하면_대표에게():
    orch = Orchestrator()
    fix = AsyncMock(return_value={"status": "error", "message": "에이전트가 파일을 바꾸지 못했습니다", "data": None})
    p = _auto_qa_patches(orch, {"ci": "failure", "failures": ["x"]})
    with p[0], p[1], p[2], p[3], p[4], p[5] as process, p[6] as stop, p[7], \
         patch.object(orch.github, "get_issue", return_value={"state": "open", "labels": ["stage/qa"]}), \
         patch("agents.development.DevelopmentAgent.fix_main_ci", fix, create=True), \
         patch.object(orch, "_deliver", new=AsyncMock()) as deliver:
        await orch._run_auto_qa("o/r", 3)
    process.assert_not_awaited()
    deliver.assert_not_awaited()
    assert "파일을 바꾸지 못했습니다" in stop.await_args.args[2]


@pytest.mark.asyncio
async def test_auto_qa_gives_up_to_boss_after_max_reworks():
    import auto_qa
    orch = Orchestrator()
    previous = [{"body": f"## ↩️ 대기로 이동\n\n{auto_qa.FAILED_NOTE}."}] * auto_qa.MAX_REWORKS
    p = _auto_qa_patches(orch, {"ci": "failure", "failures": ["x"]}, previous)
    with p[0], p[1], p[2], p[3], p[4] as replace, p[5] as process, p[6] as stop, p[7]:
        await orch._run_auto_qa("o/r", 3)
    # 사람이 확인하는 QA 단계는 없다: 그 칸에 둔 채 멈추고 대표에게 알린다
    stop.assert_awaited_once()
    assert stop.await_args.args[:2] == ("o/r", 3) and "재작업" in stop.await_args.args[2]
    replace.assert_not_called()
    process.assert_not_awaited()


@pytest.mark.asyncio
async def test_auto_qa_without_ci_on_main_passes_after_grace(monkeypatch):
    import auto_qa
    monkeypatch.setenv("AUTO_QA_GRACE_SECONDS", "0")
    gh = Mock(branch_head_sha=Mock(return_value="abcdef1"), get_ci_status=Mock(return_value={"ci": "none"}))
    passed, _ = await auto_qa.verify(gh, "o/r", sleep=AsyncMock())
    assert passed is True


@pytest.mark.asyncio
async def test_auto_qa_timeout_is_undecided(monkeypatch):
    import auto_qa
    monkeypatch.setenv("AUTO_QA_TIMEOUT_SECONDS", "0")
    gh = Mock(branch_head_sha=Mock(return_value="abcdef1"), get_ci_status=Mock(return_value={"ci": "pending"}))
    passed, _ = await auto_qa.verify(gh, "o/r", sleep=AsyncMock())
    assert passed is None



@pytest.mark.asyncio
async def test_workflows_exist_but_ci_did_not_run_stops_without_writing_ci():
    """워크플로가 있는데 검사가 없으면 CI를 새로 만들라고 하지 않는다 (CineHouse #17: 봇 PR의 ci.yml을 고쳐 버림)"""
    gh = make_github([NO_CI])
    gh.has_workflows = Mock(return_value=True)
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert not result.merged and "CI가 돌지 않았어요" in result.message
    fixer.assert_not_called()
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_conflicting_pr_is_updated_from_base_then_merged():
    """기본 브랜치와 충돌하면 GitHub가 CI를 돌리지 않으므로 먼저 기본 브랜치를 합쳐 넣는다 (CineHouse #18)"""
    gh = make_github([OK])
    conflict = {"head_sha": "abc", "branch": "b", "state": "open", "merged": False, "mergeable": False}
    fine = {"head_sha": "def", "branch": "b", "state": "open", "merged": False, "mergeable": True}
    gh.get_pr_info = Mock(side_effect=[conflict] + [fine] * 20)
    result = await pipeline(gh).run("o/r", 1, 10, "b")
    gh.update_pr_branch.assert_called_once_with("o/r", 10)
    assert result.merged


@pytest.mark.asyncio
async def test_conflict_that_cannot_be_updated_is_resolved_by_developer():
    """GitHub가 자동으로 합치지 못하는 충돌은 개발자에게 기본 브랜치를 합쳐 해결하게 한다
    (끼어들기 리허설 rehearsal-1217 #14: 멈춘 사이 병합된 높음 이슈와 같은 파일을 고쳐 배포가 멈췄다)"""
    from delivery import CONFLICT_REQUEST
    gh = make_github([OK])
    conflict = {"head_sha": "abc", "branch": "b", "state": "open", "merged": False, "mergeable": False}
    fine = {"head_sha": "def", "branch": "b", "state": "open", "merged": False, "mergeable": True}
    gh.get_pr_info = Mock(side_effect=[conflict] + [fine] * 20)
    gh.update_pr_branch = Mock(return_value=False)
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    fixer.assert_awaited_once_with("o/r", "b", 1, [CONFLICT_REQUEST], [])
    assert result.merged


@pytest.mark.asyncio
async def test_conflict_left_after_developer_fix_stops():
    gh = make_github([OK])
    gh.get_pr_info = Mock(return_value={"head_sha": "abc", "branch": "b", "state": "open", "merged": False, "mergeable": False})
    gh.update_pr_branch = Mock(return_value=False)
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert not result.merged and "충돌" in result.message
    assert fixer.await_count == 1
    gh.squash_merge_pr.assert_not_called()


def _rabbit(cid, severity):
    icon = '<picture><img src="x"></picture>'
    return {"id": cid, "path": "a.py", "line": 1, "body": f"<!-- coderabbit-ai-generated:v1 -->\n\n**{icon} {severity}** · **Area**\n\n**Fix it.**"}


def test_only_critical_and_major_review_comments_are_fixed():
    """CodeRabbit 지적 중 Critical·Major만 고친다 (Minor 이하는 PR에 남겨 둠). 심각도가 없으면 중요하다고 본다"""
    from delivery import important_feedback
    feedback = [_rabbit(1, "Minor"), _rabbit(2, "Major"), _rabbit(3, "Critical"), _rabbit(4, "Trivial"),
                {"id": 5, "path": "a.py", "line": 1, "body": "심각도 표시 없는 지적"}]
    assert [f["id"] for f in important_feedback(feedback)] == [2, 3, 5]


@pytest.mark.asyncio
async def test_minor_only_feedback_merges_without_fix_round():
    gh = make_github([OK], feedback_rounds=[[_rabbit(1, "Minor"), _rabbit(2, "Trivial")]])
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert result.merged and fixer.await_count == 0


@pytest.mark.asyncio
async def test_setup_pr_does_not_wait_for_or_act_on_review():
    """초기 세팅 PR(뼈대·문서)과 봇 PR은 CodeRabbit 리뷰를 요청하지도 기다리지도 않고 CI가 통과하면 병합한다"""
    pending_review = {"ci": "success", "review": "pending", "failures": []}
    gh = make_github([pending_review], feedback_rounds=[[_rabbit(1, "Major")]])
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer, use_review=False).run("o/r", 1, 10, "b")
    assert result.merged and fixer.await_count == 0
    gh.get_review_feedback.assert_not_called()
    gh.add_comment.assert_not_called()
    gh.review_arrived.assert_not_called()


@pytest.mark.asyncio
async def test_resumed_watch_keeps_counting_fix_rounds():
    """서버를 다시 켜 이어 갈 때는 앞서 고친 횟수부터 센다 (재시작마다 1회차로 돌아가 끝없이 고치지 않게)"""
    gh = make_github([FAIL])
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b", start_round=2)  # 한도 2(테스트 설정)
    assert not result.merged and fixer.await_count == 0


def test_fix_rounds_so_far_counts_after_the_pr_was_opened():
    from orchestrator import fix_rounds_so_far
    comments = [{"body": "PR #5을 올렸습니다."}, {"body": "수정 1회차: …"}, {"body": "수정 2회차: …"},
                {"body": "PR #7을 올렸습니다."}, {"body": "수정 1회차: …"}]
    assert fix_rounds_so_far(comments, 5) == 2
    assert fix_rounds_so_far(comments, 7) == 1
    assert fix_rounds_so_far(comments, 9) == 0


def test_review_wait_is_ten_minutes_by_default(monkeypatch):
    """CodeRabbit 리뷰는 기본 15분까지 기다린다 (리뷰는 반드시 받는다. test-3 #23에서 9분 47초가 걸려 10분에서 늘림, 2026-12-18 대표 결정)"""
    import delivery
    monkeypatch.delenv("DELIVERY_REVIEW_TIMEOUT_SECONDS", raising=False)
    assert delivery._cfg()["review_timeout"] == 900


@pytest.mark.asyncio
async def test_review_is_requested_once_per_commit_and_awaited():
    """개발 PR은 커밋마다 `@coderabbitai review`를 한 번 달아 리뷰를 요청하고, 리뷰가 올 때까지 병합하지 않는다"""
    # 요청 전 확인(없음) → 기다리는 동안 두 번 더 없음 → 도착
    gh = make_github([OK], review=(False, False, False, True))
    result = await pipeline(gh).run("o/r", 1, 7, "b")
    assert result.merged
    gh.add_comment.assert_called_once_with("o/r", 7, "@coderabbitai review")
    assert gh.review_arrived.call_count == 4


@pytest.mark.asyncio
async def test_existing_review_of_the_commit_is_not_requested_again():
    """이 커밋의 리뷰가 이미 와 있으면(서버를 다시 켠 뒤 이어 감시) 또 부르지 않는다"""
    gh = make_github([OK], review=(True,))
    result = await pipeline(gh).run("o/r", 1, 7, "b")
    assert result.merged
    gh.add_comment.assert_not_called()


@pytest.mark.asyncio
async def test_no_review_within_the_limit_stops_without_merging(monkeypatch):
    """리뷰가 제한 시간 안에 오지 않으면 CI가 통과해도 병합하지 않고 멈춘다"""
    monkeypatch.setenv("DELIVERY_REVIEW_TIMEOUT_SECONDS", "0")
    gh = make_github([OK], review=(False,))
    result = await pipeline(gh).run("o/r", 1, 7, "b")
    assert not result.merged and "CodeRabbit 리뷰" in result.message
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_ci_failure_is_fixed_even_when_review_did_not_arrive(monkeypatch):
    """리뷰가 안 왔어도 CI 실패가 있으면 그것부터 고치고, 고친 커밋에서 리뷰를 다시 요청한다"""
    monkeypatch.setenv("DELIVERY_REVIEW_TIMEOUT_SECONDS", "0")
    gh = make_github([FAIL, OK], review=(False, False, False, True))
    fixed = []
    gh.get_pr_info = Mock(side_effect=lambda *a: {"head_sha": "b2" if fixed else "a1", "branch": "b", "state": "open", "merged": False, "mergeable": True})

    async def fixer(*a):
        fixed.append(1)
        return True

    result = await pipeline(gh, fixer).run("o/r", 1, 7, "b")
    assert result.merged and len(fixed) == 1 and gh.add_comment.call_count == 2


def _review_client(conclusion=None, status="completed", reviews=(), comment=""):
    """PR 머리 커밋의 CodeRabbit 검사 실행과 PR 리뷰·코멘트를 흉내 낸다 (모두 커밋 뒤의 것)"""
    from datetime import datetime, timezone
    when = datetime(2026, 12, 18, 4, 0, tzinfo=timezone.utc)
    runs = [] if conclusion is None and status == "completed" else [_run("CodeRabbit", status=status, conclusion=conclusion)]
    gh = _client_with(runs=runs)
    gh._check_rate_limit = Mock()
    repo = gh.client.get_repo.return_value
    pr = repo.get_pull.return_value
    pr.head.sha = "abc"
    pr.get_reviews.return_value = [Mock(user=Mock(login="coderabbitai[bot]"), submitted_at=when) for _ in reviews]
    repo.get_issue.return_value.get_comments.return_value = (
        [Mock(user=Mock(login="coderabbitai[bot]"), body=comment, created_at=when, updated_at=when)] if comment else [])
    return gh


SINCE = "2026-12-18T03:56:19+00:00"


def test_건너뜀_안내는_리뷰_도착으로_보지_않는다():
    """별 10개 미만 저장소의 '자동 리뷰 건너뜀' 안내를 리뷰로 봐서 요청 없이 병합했다 (test-3 PR #20)"""
    gh = _review_client(conclusion="skipped", comment="<!-- skip review by coderabbit.ai -->\nfewer than 10 stars")
    assert gh.review_arrived("o/r", 20, SINCE) is False


def test_리뷰가_진행_중이면_도착으로_보지_않는다():
    """요청 뒤 CodeRabbit이 진행 상황으로 코멘트를 고쳐 쓴 것을 리뷰로 봐서 37초 만에 병합했다 (test-3 PR #22)"""
    gh = _review_client(status="in_progress", comment="<!-- summarize by coderabbit.ai -->\n리뷰 진행 중")
    assert gh.review_arrived("o/r", 22, SINCE) is False


def test_코멘트만_있고_검사_결과가_없으면_도착으로_보지_않는다():
    gh = _review_client(comment="<!-- summarize by coderabbit.ai -->\n## Walkthrough")
    assert gh.review_arrived("o/r", 22, SINCE) is False


def test_CodeRabbit_검사가_성공으로_끝나면_리뷰_도착이다():
    assert _review_client(conclusion="success").review_arrived("o/r", 22, SINCE) is True


def test_제출된_리뷰가_있으면_리뷰_도착이다():
    assert _review_client(conclusion="skipped", reviews=(1,)).review_arrived("o/r", 22, SINCE) is True


@pytest.mark.asyncio
async def test_리뷰_한도에_걸리면_안내된_시각까지_기다렸다가_다시_요청한다(monkeypatch):
    """CodeRabbit이 "N분 뒤 다음 리뷰 가능"이라고 하면 멈추지 않고 그때 다시 요청한다 (test-4 #10: 한도로 멈춰 대표가 손으로 재개했다)"""
    import delivery
    monkeypatch.setenv("DELIVERY_REVIEW_TIMEOUT_SECONDS", "900")
    clock = [0.0]
    monkeypatch.setattr(delivery.time, "monotonic", lambda: clock[0])

    async def tick(_seconds):
        clock[0] += 60  # 감시 한 바퀴에 1분이 지난 것으로 본다

    gh = make_github([OK], review=(False,))
    limit = [27]
    gh.review_limit_minutes = Mock(side_effect=lambda *a, **k: limit[0])

    def arrived(*a, **k):
        # 다시 요청한 뒤(두 번째 요청 코멘트)부터 리뷰가 온다
        return gh.add_comment.call_count >= 2
    gh.review_arrived = Mock(side_effect=arrived)
    original = gh.add_comment

    def comment(*a, **k):
        if gh.add_comment.call_count >= 2:
            limit[0] = None  # 다시 요청하면 한도 안내는 옛것이 된다
        return original(*a, **k)
    gh.add_comment = Mock(side_effect=comment)

    result = await DeliveryPipeline(gh, AsyncMock(return_value=True), sleep=tick).run("o/r", 1, 7, "b")
    assert result.merged
    assert gh.add_comment.call_count == 2  # 처음 요청 + 한도가 풀린 뒤 다시 요청
    assert clock[0] >= 27 * 60  # 안내된 시각이 지나기 전에는 다시 요청하지 않았다


def test_한도_안내에서_남은_분을_읽는다():
    gh = _review_client(comment="> [!WARNING]\n> ## Review limit reached\n> **Next included review available in 27 minutes.**")
    assert gh.review_limit_minutes("o/r", 16, SINCE) == 27
    assert _review_client(comment="<!-- summarize by coderabbit.ai -->").review_limit_minutes("o/r", 16, SINCE) is None
    hours = _review_client(comment="## Review limit reached\nNext included review available in 1 hour and 5 minutes.")
    assert hours.review_limit_minutes("o/r", 16, SINCE) == 65


@pytest.mark.asyncio
async def test_리뷰는_PR당_첫_커밋만_받고_수정_커밋은_CI만_본다(monkeypatch):
    """리뷰 한도를 아끼려고 PR에 리뷰가 한 번 왔으면 수정 커밋에는 다시 요청하지 않는다 (2026-12-18 대표 결정)"""
    monkeypatch.setenv("DELIVERY_REVIEW_TIMEOUT_SECONDS", "0")
    gh = make_github([FAIL, OK], review=(False, True))
    fixed = []
    gh.get_pr_info = Mock(side_effect=lambda *a: {"head_sha": "b2" if fixed else "a1", "branch": "b", "state": "open", "merged": False, "mergeable": True})
    gh.pr_reviewed = Mock(side_effect=lambda *a, **k: bool(fixed))  # 첫 커밋에서 리뷰를 받았다
    # 수정 커밋(b2)에는 리뷰가 오지 않는다: 다시 요청하면 제한 시간 0이라 멈춘다
    gh.review_arrived = Mock(side_effect=lambda *a, **k: not fixed and gh.add_comment.call_count >= 1)

    async def fixer(*a):
        fixed.append(1)
        return True

    result = await pipeline(gh, fixer).run("o/r", 1, 7, "b")
    assert result.merged and len(fixed) == 1
    assert gh.add_comment.call_count == 1  # 첫 커밋에만 리뷰 요청


def test_PR에_리뷰가_한_번이라도_있었는지_본다():
    assert _review_client(conclusion="skipped", reviews=(1,)).pr_reviewed("o/r", 22) is True
    assert _review_client(conclusion="skipped").pr_reviewed("o/r", 22) is False


@pytest.mark.asyncio
async def test_리뷰가_진행_중이면_제한_시간이_지나도_기다린다(monkeypatch):
    """wavve-copy #9·#13: CodeRabbit이 리뷰하는 중인데 15분 제한으로 멈췄고, 리뷰는 곧 도착했다 (#13은 44초 뒤)"""
    import delivery
    monkeypatch.setenv("DELIVERY_REVIEW_TIMEOUT_SECONDS", "900")
    clock = [0.0]
    monkeypatch.setattr(delivery.time, "monotonic", lambda: clock[0])

    async def tick(_seconds):
        clock[0] += 60

    gh = make_github([OK], review=(False,))
    gh.review_in_progress = Mock(return_value=True)
    # 요청하고 20분 뒤에 리뷰가 끝난다
    gh.review_arrived = Mock(side_effect=lambda *a, **k: clock[0] >= 20 * 60)
    result = await DeliveryPipeline(gh, AsyncMock(return_value=True), sleep=tick).run("o/r", 1, 7, "b")
    assert result.merged
    gh.add_comment.assert_called_once_with("o/r", 7, "@coderabbitai review")


@pytest.mark.asyncio
async def test_리뷰가_60분_넘게_진행_중이면_멈춘다(monkeypatch):
    import delivery
    monkeypatch.setenv("DELIVERY_REVIEW_TIMEOUT_SECONDS", "900")
    clock = [0.0]
    monkeypatch.setattr(delivery.time, "monotonic", lambda: clock[0])

    async def tick(_seconds):
        clock[0] += 60

    gh = make_github([OK], review=(False,))
    gh.review_in_progress = Mock(return_value=True)
    result = await DeliveryPipeline(gh, AsyncMock(return_value=True), sleep=tick).run("o/r", 1, 7, "b")
    assert not result.merged and "CodeRabbit 리뷰" in result.message
    assert 60 * 60 <= clock[0] < 70 * 60


@pytest.mark.asyncio
async def test_CI_실패는_한_번_다시_돌려_보고_통과하면_고치지_않는다():
    """#14는 PR에서 통과한 E2E가 main에서 실패했다: 불안정한 테스트는 수정 횟수로 세기 전에 한 번 다시 돌린다"""
    gh = make_github([FAIL, OK])
    gh.rerun_failed_ci = Mock(return_value=True)
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert result.merged and result.fix_rounds == 0
    fixer.assert_not_called()
    gh.rerun_failed_ci.assert_called_once_with("o/r", "abc")


@pytest.mark.asyncio
async def test_다시_돌려도_실패하면_그때_고친다():
    gh = make_github([FAIL, FAIL, OK])
    gh.rerun_failed_ci = Mock(return_value=True)
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert result.merged and result.fix_rounds == 1
    fixer.assert_awaited_once()
    # 같은 커밋은 한 번만 다시 돌린다
    gh.rerun_failed_ci.assert_called_once()


@pytest.mark.asyncio
async def test_다시_돌려도_같은_린트_실패는_재실행하지_않고_바로_고친다():
    """서식·린트·타입 오류는 다시 돌려도 같다 (wavve-copy-4 #9: prettier 실패를 매번 다시 돌려 2분씩 헛기다림)"""
    lint_fail = {"ci": "failure", "review": "done",
                 "failures": ["verify\n  로그 끝부분:\n```\n[warn] Code style issues found in 2 files. Run Prettier with --write to fix.\n```"]}
    gh = make_github([lint_fail, OK])
    gh.rerun_failed_ci = Mock(return_value=True)
    fixer = AsyncMock(return_value=True)
    result = await pipeline(gh, fixer).run("o/r", 1, 10, "b")
    assert result.merged and result.fix_rounds == 1
    gh.rerun_failed_ci.assert_not_called()


@pytest.mark.parametrize("log, same", [
    ("src/a.ts(3,1): error TS2322: Type 'string'", True),
    ("✖ 3 problems (3 errors, 0 warnings)", True),
    ("ERR_PNPM_OUTDATED_LOCKFILE  Cannot install with frozen-lockfile", True),
    ("1 failed, 20 passed (e2e/home.spec.ts timeout)", False),
    # 명령 문자열은 성공한 단계에도 찍힌다: 일시적 네트워크 오류를 고정 실패로 보면 안 된다 (CodeRabbit 지적)
    ("Run pnpm install --frozen-lockfile\nERR_PNPM_META_FETCH_FAIL request failed, reason: getaddrinfo EAI_AGAIN", False),
    ("$ prettier --check .\nAll matched files use Prettier code style!\n1 failed (e2e timeout)", False),
])
def test_다시_돌려도_같은_실패를_알아본다(log, same):
    from delivery import deterministic_failure
    assert deterministic_failure([f"verify\n```\n{log}\n```"]) is same


def test_CodeRabbit_검사가_진행_중인지_본다():
    assert _review_client(status="in_progress").review_in_progress("o/r", 22) is True
    assert _review_client(status="queued").review_in_progress("o/r", 22) is True
    assert _review_client(conclusion="success").review_in_progress("o/r", 22) is False
    assert _review_client().review_in_progress("o/r", 22) is False


def test_실패한_CI_실행의_실패한_잡만_다시_돌린다():
    gh = _review_client()
    repo = gh.client.get_repo.return_value
    failed = Mock(conclusion="failure")
    passed = Mock(conclusion="success")
    repo.get_workflow_runs.return_value = [failed, passed]
    assert gh.rerun_failed_ci("o/r", "abc") is True
    repo.get_workflow_runs.assert_called_once_with(head_sha="abc")
    failed.rerun_failed_jobs.assert_called_once()
    passed.rerun_failed_jobs.assert_not_called()
    repo.get_workflow_runs.return_value = [passed]
    assert gh.rerun_failed_ci("o/r", "abc") is False


@pytest.mark.asyncio
async def test_디자인_QA가_미달이면_차이를_고친_뒤_병합한다():
    """화면 작업 PR은 병합 전에 레퍼런스와 같은 크기로 찍어 기계로 비교한다 (2026-12-19 대표 결정, wavve-copy 유사도 약 40점)"""
    import design_ref
    gh = make_github([OK])
    verdicts = [(40, ["헤더: 레퍼런스는 높이 74px 헤더가 있는데 지금은 없음"]), (95, [])]
    check = AsyncMock(side_effect=lambda: verdicts.pop(0))
    fixer = AsyncMock(return_value=True)
    result = await DeliveryPipeline(gh, fixer, sleep=AsyncMock(), design_check=check).run("o/r", 1, 7, "b")
    assert result.merged and result.fix_rounds == 0
    failures = fixer.await_args.args[3]
    assert failures and failures[0].startswith(design_ref.DESIGN_MARKER) and "헤더" in failures[0]


@pytest.mark.asyncio
async def test_디자인_QA가_두_번_고쳐도_미달이면_멈춘다():
    gh = make_github([OK])
    check = AsyncMock(return_value=(40, ["포인트 색 다름"]))
    fixer = AsyncMock(return_value=True)
    result = await DeliveryPipeline(gh, fixer, sleep=AsyncMock(), design_check=check).run("o/r", 1, 7, "b")
    assert not result.merged and "디자인 QA" in result.message
    assert fixer.await_count == 2
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_앱을_찍지_못하면_디자인_QA를_건너뛰고_병합한다():
    gh = make_github([OK])
    result = await DeliveryPipeline(gh, AsyncMock(return_value=True), sleep=AsyncMock(),
                                    design_check=AsyncMock(return_value=None)).run("o/r", 1, 7, "b")
    assert result.merged


@pytest.mark.asyncio
async def test_화면_작업_PR만_디자인_QA를_건다():
    orch = Orchestrator()
    task = Task(stage=Stage.DEVELOPMENT, issue_number=3, repo_owner="o", repo_name="r")
    seen = {}

    class FakePipeline:
        def __init__(self, *a, **k):
            seen["design_check"] = k.get("design_check")

        async def run(self, *a, **k):
            from delivery import DeliveryResult
            return DeliveryResult(False, "x", aborted=True)

    backend = "- **화면 대상**: 화면 없음"
    # 화면이 없는 저장소(백엔드)는 화면처럼 보이는 제목이어도 디자인 QA를 걸지 않는다
    for title, rules, expected in (("메인: 헤더·배너", "", True), ("백엔드 기반: DB 스키마", "", False), ("회원: 로그인 API", backend, False)):
        with patch.object(orch, "get_agent", return_value=Mock(fix_pull_request=AsyncMock())), \
             patch("delivery.DeliveryPipeline", FakePipeline), \
             patch.object(orch.github, "read_file", return_value=rules), \
             patch.object(orch.github, "add_comment"), \
             patch.object(orch.github, "get_issue", return_value={"title": title, "body": "", "labels": ["stage/qa"]}), \
             patch("websocket.manager.broadcast", new=AsyncMock()):
            await orch._deliver(task, "o/r", {"pr_number": 7, "branch": "agent/x"})
        assert (seen["design_check"] is not None) is expected


@pytest.mark.asyncio
async def test_디자인_QA는_점수와_레퍼런스_캡처를_상세_창용으로_남긴다(monkeypatch, tmp_path):
    import json
    import design_ref
    monkeypatch.setenv("DESIGN_QA_DIR", str(tmp_path / "qa"))
    repo_path = tmp_path / "repo"
    (repo_path / "docs/design").mkdir(parents=True)
    (repo_path / "docs/design/reference-desktop.png").write_bytes(b"ref")
    orch = Orchestrator()
    ref = {"background": "rgb(27, 27, 27)", "header_height": 74}

    def fake_capture(path, keep, target="responsive"):
        keep.mkdir(parents=True, exist_ok=True)
        (keep / "app-desktop.png").write_bytes(b"app")
        return {"background": "rgb(27, 27, 27)", "header_height": 0}
    agent = Mock(_checkout_for_fix=Mock(return_value=repo_path))
    with patch.object(orch.github, "read_file", return_value=json.dumps({"desktop": ref})), \
         patch.object(orch, "get_agent", return_value=agent), \
         patch("design_ref.capture_app", side_effect=fake_capture):
        verdict = await orch._design_checker("o/r", 3, "메인: 헤더", "agent/x", AsyncMock())()
    keep = design_ref.qa_dir("o/r", 3)
    saved = json.loads((keep / "result.json").read_text(encoding="utf-8"))
    assert saved["score"] == verdict[0] and any("헤더" in d for d in saved["diffs"])
    assert (keep / "reference-desktop.png").read_bytes() == b"ref"


@pytest.mark.asyncio
async def test_사전_비교를_통과한_커밋이면_디자인_QA가_다시_찍지_않는다(monkeypatch, tmp_path):
    """최소 기준은 개발자가 맞춰 온다: 같은 커밋을 QA에서 다시 찍지 않는다 (2026-12-19 대표 지시)"""
    import json
    import design_ref
    monkeypatch.setenv("DESIGN_QA_DIR", str(tmp_path / "qa"))
    design_ref.save_result("o/r", 4, tmp_path, 90, [], sha="abc")
    orch = Orchestrator()
    with patch.object(orch.github, "read_file", return_value=json.dumps({"desktop": {"background": "rgb(0, 0, 0)"}})), \
         patch.object(orch.github, "branch_head_sha", return_value="abc"), \
         patch("design_ref.capture_app") as capture:
        verdict = await orch._design_checker("o/r", 4, "메인", "agent/x", AsyncMock())()
    assert verdict == (90, [])
    capture.assert_not_called()


@pytest.mark.asyncio
async def test_이슈가_닫혔으면_PR_감시가_끝나도_멈춤_표시를_하지_않는다():
    """wavve-copy-2 #11: 건너뛰려고 닫은 이슈에 PR이 닫혔다며 멈춤 라벨이 붙었다"""
    orch = Orchestrator()
    task = Task(stage=Stage.DEVELOPMENT, issue_number=11, repo_owner="o", repo_name="r")

    class FakePipeline:
        def __init__(self, *a, **k):
            pass

        async def run(self, *a, **k):
            from delivery import DeliveryResult
            return DeliveryResult(False, "PR이 병합되지 않고 닫혔어요")

    with patch.object(orch, "get_agent", return_value=Mock(fix_pull_request=AsyncMock())), \
         patch("delivery.DeliveryPipeline", FakePipeline), \
         patch.object(orch.github, "add_comment") as comment, \
         patch.object(orch.github, "get_issue", return_value={"title": "백엔드 기반", "body": "", "labels": ["stage/closed"], "state": "closed"}), \
         patch.object(orch, "_mark_stopped", new=AsyncMock()) as stopped, \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch._deliver(task, "o/r", {"pr_number": 20, "branch": "agent/x"})
    stopped.assert_not_awaited()
    assert not any("멈췄어요" in c.args[2] for c in comment.call_args_list)
