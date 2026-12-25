"""점검 이슈 자동 처리: 대표 개입 없이 해결 확인·설정 조치·닫기까지 하는지"""
from unittest.mock import AsyncMock, Mock, patch

import pytest

import inspection_fix as fix
from orchestrator import Orchestrator, Stage, Task

DEPENDABOT_OFF = "Dependabot 보안 경고가 꺼져 있어 의존성 취약점을 알 수 없습니다"
NO_CONFIG = "의존성 자동 업데이트 설정"

# 정상 저장소의 원자료 (assess가 아무 항목도 내지 않는다)
HEALTHY = {"repo": "o/r", "ci": "success", "dependabot_alerts": {}, "dependabot_config": True,
           "changelog_version": "0.1.0", "release": "v0.1.0", "open_pulls": []}


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(fix, "RECHECK_WAITS", (0,))


def test_finding_key_matches_the_screen_rule():
    """화면(RepoHealthPanel.findingKey)과 같은 규칙이어야 이슈 표식과 점검 항목이 맞는다"""
    assert fix.finding_key("의존성 자동 업데이트 설정(.github/dependabot.yml)이 없습니다") == NO_CONFIG
    assert fix.finding_key("7일 넘게 열린 PR 2건: #3, #4") == "N일 넘게 열린 PR N건"
    assert fix.finding_key("CHANGELOG 0.2.0의 릴리스가 없습니다 (최신 릴리스 v0.1.0)") == "CHANGELOG N의 릴리스가 없습니다"
    assert fix.marker_key(f"설명\n<!-- inspection: {NO_CONFIG} -->") == NO_CONFIG
    assert fix.marker_key("일반 이슈") is None


def test_kinds():
    assert fix.kind_of(DEPENDABOT_OFF) == "dependabot_alerts"
    assert fix.kind_of("CHANGELOG N의 릴리스가 없습니다") == "release"
    assert fix.kind_of("N일 넘게 열린 PR N건") == "stale_prs"
    assert fix.kind_of("점검하지 못했습니다") == "manual"
    assert fix.kind_of(NO_CONFIG) == "code"
    assert fix.kind_of("main 브랜치 CI 실패") == "code"


@pytest.mark.asyncio
async def test_already_fixed_issue_is_resolved():
    gh = Mock(repo_snapshot=Mock(return_value=HEALTHY))
    outcome, _ = await fix.handle_start(gh, "o/r", NO_CONFIG)
    assert outcome == fix.RESOLVED


@pytest.mark.asyncio
async def test_dependabot_alerts_are_enabled_by_api_then_resolved():
    off = {**HEALTHY, "dependabot_alerts": None}
    gh = Mock(repo_snapshot=Mock(side_effect=[off, HEALTHY]), enable_vulnerability_alerts=Mock())
    outcome, note = await fix.handle_start(gh, "o/r", fix.finding_key(DEPENDABOT_OFF))
    gh.enable_vulnerability_alerts.assert_called_once_with("o/r")
    assert outcome == fix.RESOLVED and "켰어요" in note


@pytest.mark.asyncio
async def test_api_permission_error_asks_the_boss():
    off = {**HEALTHY, "dependabot_alerts": None}
    gh = Mock(repo_snapshot=Mock(return_value=off), enable_vulnerability_alerts=Mock(side_effect=RuntimeError("403")))
    outcome, note = await fix.handle_start(gh, "o/r", fix.finding_key(DEPENDABOT_OFF))
    assert outcome == fix.MANUAL and "403" in note
    # v4.0.0부터 보드에 QA 칸이 없다: 따라 할 수 있는 칸(종료)을 안내한다
    assert "QA" not in note and "종료 칸" in note


@pytest.mark.asyncio
async def test_사람만_할_수_있는_항목은_종료_칸으로_옮기라고_안내한다(monkeypatch):
    async def present(*_):
        return True

    monkeypatch.setattr(fix, "still_present", present)
    outcome, note = await fix.handle_start(Mock(), "o/r", "점검하지 못했습니다 (권한 부족)")
    assert outcome == fix.MANUAL and "QA" not in note and "종료 칸" in note


@pytest.mark.asyncio
async def test_code_items_go_through_normal_development():
    gh = Mock(repo_snapshot=Mock(return_value={**HEALTHY, "dependabot_config": False}))
    outcome, _ = await fix.handle_start(gh, "o/r", NO_CONFIG)
    assert outcome == fix.PROCEED


def _stale_repo(*pulls):
    return {**HEALTHY, "open_pulls": [{"number": n, "author": who, "created_at": "2020-01-01T00:00:00+00:00"} for n, who in pulls]}


def _pr_gh(snap, branches, ci="success", merged=True):
    return Mock(
        repo_snapshot=Mock(return_value=snap),
        get_pr_info=Mock(side_effect=lambda repo, n: {"branch": branches[n], "head_sha": f"s{n}"}),
        get_ci_status=Mock(return_value={"ci": ci}),
        squash_merge_pr=Mock(return_value={"merged": merged, "message": "충돌"}),
    )


@pytest.mark.asyncio
async def test_stale_human_pr_needs_the_boss():
    gh = _pr_gh(_stale_repo((3, "someone")), {3: "feature"})
    outcome, note = await fix.handle_start(gh, "o/r", "N일 넘게 열린 PR N건")
    assert outcome == fix.MANUAL and "#3" in note
    gh.squash_merge_pr.assert_not_called()


@pytest.mark.asyncio
async def test_stale_bot_pr_with_green_ci_is_merged_and_agent_pr_left_to_recovery():
    gh = _pr_gh(_stale_repo((4, "dependabot[bot]"), (5, "acme")), {4: "dependabot/npm/x", 5: "agent/issue-9-a"})
    outcome, note = await fix.handle_start(gh, "o/r", "N일 넘게 열린 PR N건")
    gh.squash_merge_pr.assert_called_once_with("o/r", 4, "s4")
    assert outcome == fix.RESOLVED and "#4" in note and "#5" in note


@pytest.mark.asyncio
async def test_stale_bot_pr_with_red_ci_is_not_merged():
    gh = _pr_gh(_stale_repo((4, "dependabot[bot]")), {4: "dependabot/npm/x"}, ci="failure")
    outcome, _ = await fix.handle_start(gh, "o/r", "N일 넘게 열린 PR N건")
    assert outcome == fix.MANUAL
    gh.squash_merge_pr.assert_not_called()


# ---- 오케스트레이터 연결 ----

def _issue(body):
    return {"number": 11, "title": "[점검]", "body": body, "labels": ["stage/pending"]}


@pytest.mark.asyncio
async def test_resolved_inspection_issue_is_closed_without_kickoff():
    orch = Orchestrator()
    task = Task(stage=Stage.PENDING, issue_number=11, repo_owner="o", repo_name="r")
    agent = AsyncMock()
    with patch.object(orch.github, "get_issue", return_value=_issue(f"<!-- inspection: {NO_CONFIG} -->")), \
         patch.object(orch.github, "get_comments", return_value=[]), \
         patch.object(orch.github, "repo_snapshot", return_value=HEALTHY), \
         patch.object(orch.github, "add_comment") as comment, \
         patch.object(orch.github, "replace_label_group") as replace, \
         patch.object(orch.github, "set_issue_state") as state, \
         patch.object(orch, "get_agent", return_value=agent), \
         patch.object(orch, "process_stage", new=AsyncMock()) as process, \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch._execute_task(task)

    agent.execute.assert_not_awaited()
    process.assert_not_awaited()
    replace.assert_called_once_with("o/r", 11, "stage/", "stage/closed")
    state.assert_called_once_with("o/r", 11, "closed")
    assert fix.RESOLVED_HEADER in comment.call_args.args[2]


@pytest.mark.asyncio
async def test_manual_inspection_issue_stops_for_the_boss_with_note():
    """사람만 할 수 있는 점검 항목: 착수·개발로 보내지 않고 그 칸에서 멈추고 대표에게 알린다 (사람 QA 단계는 없다)"""
    orch = Orchestrator()
    task = Task(stage=Stage.PENDING, issue_number=11, repo_owner="o", repo_name="r")
    stale = _stale_repo((3, "someone"))
    with patch.object(orch.github, "get_pr_info", return_value={"branch": "feature", "head_sha": "s"}), \
         patch.object(orch.github, "get_issue", return_value=_issue("<!-- inspection: N일 넘게 열린 PR N건 -->")), \
         patch.object(orch.github, "get_comments", return_value=[]), \
         patch.object(orch.github, "repo_snapshot", return_value=stale), \
         patch.object(orch.github, "add_comment") as comment, \
         patch.object(orch.github, "add_label") as label, \
         patch("mac_notify.notify") as notify, \
         patch("websocket.manager.broadcast", new=AsyncMock()), \
         patch.object(orch, "get_agent", return_value=AsyncMock()) as get_agent:
        await orch._execute_task(task)

    assert comment.call_args.args[2].startswith("## ⚠️ 대표 확인이 필요해 멈췄어요")
    label.assert_called_once_with("o/r", 11, "status/stopped")
    notify.assert_called_once()
    get_agent.assert_not_called()


@pytest.mark.asyncio
async def test_merged_inspection_fix_closes_when_resolved_else_stops_for_the_boss():
    orch = Orchestrator()
    orch.github = Mock(get_issue=Mock(return_value={"state": "open", "labels": ["stage/qa"]}))
    body = f"<!-- inspection: {NO_CONFIG} -->"
    # 병합 커밋을 넘겨 그 커밋의 CI를 보게 한다
    with patch("inspection_fix.still_present", new=AsyncMock(return_value=False)) as present, \
         patch.object(orch, "_close_resolved", new=AsyncMock()) as close, \
         patch.object(orch, "_stop_for_boss", new=AsyncMock()) as stop:
        await orch._finish_after_merge("o/r", 10, body, "abc")
    assert present.await_args.kwargs == {"sha": "abc"}
    close.assert_awaited_once()
    stop.assert_not_awaited()

    with patch("inspection_fix.still_present", new=AsyncMock(return_value=True)), \
         patch.object(orch, "_close_resolved", new=AsyncMock()) as close, \
         patch.object(orch, "_stop_for_boss", new=AsyncMock()) as stop:
        await orch._finish_after_merge("o/r", 10, body)
    close.assert_not_awaited()
    assert stop.await_args.args[:2] == ("o/r", 10)


def test_closing_an_issue_clears_the_inspection_cache():
    """점검 이슈가 자동으로 닫히면 점검 탭이 5분 캐시 대신 새 결과를 읽는다"""
    from routers import inspection
    inspection._cache["at"] = 12345.0
    inspection._on_broadcast({"type": "issue_updated", "issue_id": 1, "repo": "o/r", "new_stage": "qa"})
    assert inspection._cache["at"] == 12345.0
    inspection._on_broadcast({"type": "issue_updated", "issue_id": 1, "repo": "o/r", "new_stage": "closed"})
    assert inspection._cache["at"] == 0.0


# ---- 자동 점검: 대표가 버튼을 누르지 않아도 이상 항목을 이슈로 등록 ----

def _health(repo, findings):
    return {"checked_at": "t", "repos": [{"repo": repo, "level": "심각", "findings": findings}]}


async def _auto(monkeypatch, health, managed=("o/r",), open_issues=(), closed_issues=()):
    import json as _json
    from fastapi.responses import JSONResponse
    from routers import inspection, issues as issues_router

    issues_router._recent_findings.clear()
    monkeypatch.setattr(inspection, "_load", AsyncMock(return_value=health))
    monkeypatch.setattr(inspection.common, "all_repos", lambda: list(managed))
    monkeypatch.setattr(inspection.inspection_fix, "tidy_pulls", AsyncMock(return_value=([], [], [], [])))
    gh = inspection.orchestrator.github
    monkeypatch.setattr(gh, "get_issues", Mock(side_effect=lambda repo, state="open", *a: list(open_issues if state == "open" else closed_issues)))
    create = AsyncMock(return_value=JSONResponse({"issue": {"number": 21}}))
    monkeypatch.setattr(issues_router, "_create_issue", create)
    created = await inspection.auto_inspect()
    return created, create, _json


@pytest.mark.asyncio
async def test_auto_inspect_registers_new_findings_with_marker_and_priority(monkeypatch):
    created, create, _ = await _auto(monkeypatch, _health("o/r", [{"level": "심각", "text": "의존성 보안 경고 높음 이상 1건"}]))
    assert created == ["o/r#21"]
    repo, title, body, priority, _extra = create.await_args.args
    assert (repo, title, priority) == ("o/r", "[점검] 의존성 보안 경고 높음 이상 1건", "높음")
    assert "<!-- inspection: 의존성 보안 경고 높음 이상 N건 -->" in body


@pytest.mark.asyncio
async def test_auto_inspect_skips_existing_recently_closed_failed_and_unmanaged(monkeypatch):
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    findings = [
        {"level": "경고", "text": "main 브랜치에 CI 검사가 없습니다 (자동 병합의 안전장치가 없음)"},
        {"level": "주의", "text": NO_CONFIG + "(.github/dependabot.yml)이 없습니다"},
        {"level": "경고", "text": "점검하지 못했습니다: 403"},
    ]
    open_issues = [{"number": 5, "body": "<!-- inspection: main 브랜치에 CI 검사가 없습니다 -->"}]
    closed_issues = [{"number": 6, "body": f"<!-- inspection: {NO_CONFIG} -->", "closed_at": now}]
    created, create, _ = await _auto(monkeypatch, _health("o/r", findings), open_issues=open_issues, closed_issues=closed_issues)
    assert created == [] and not create.await_count

    created, create, _ = await _auto(monkeypatch, _health("o/other", findings[:1]))
    assert created == [] and not create.await_count


@pytest.mark.asyncio
async def test_failing_bot_pr_is_reported_for_fixing():
    gh = _pr_gh(_stale_repo((4, "dependabot[bot]")), {4: "dependabot/npm/vite"}, ci="failure")
    merged, _, _, failing = await fix.tidy_pulls(gh, "o/r")
    assert merged == [] and failing == [(4, "dependabot/npm/vite", "ci")]


@pytest.mark.asyncio
async def test_fix_bot_pull_runs_one_at_a_time_and_skips_stopped_prs():
    import asyncio
    import orchestrator as orch_module
    orch = Orchestrator()
    gate = asyncio.Event()

    async def slow_fix(*a):
        await gate.wait()

    with patch.object(orch.github, "get_comments", return_value=[]), \
         patch.object(orch, "_fix_bot_pull", side_effect=slow_fix):
        assert await orch.fix_bot_pull("o/r", 4, "b") is True
        # 이미 하나가 도는 중이면 다음 봇 PR은 시작하지 않는다
        assert await orch.fix_bot_pull("o/r", 5, "b") is False
        gate.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    stopped = [{"body": f"{orch_module.BOT_FIX_STOPPED_HEADER}\n\nCI 실패"}]
    with patch.object(orch.github, "get_comments", return_value=stopped):
        assert await orch.fix_bot_pull("o/r", 4, "b") is False


@pytest.mark.asyncio
async def test_bot_pr_fix_failure_leaves_stop_marker_on_pr():
    import orchestrator as orch_module
    orch = Orchestrator()

    async def fake_run(self, *a, **k):
        from delivery import DeliveryResult
        return DeliveryResult(False, "CI 실패가 3번 고친 뒤에도 남아 있어 멈췄습니다")

    with patch.object(orch, "get_agent", return_value=Mock(fix_pull_request=AsyncMock())), \
         patch("delivery.DeliveryPipeline.run", new=fake_run), \
         patch.object(orch.github, "add_comment") as comment:
        await orch._fix_bot_pull("o/r", 4, "dependabot/npm/vite")
    assert comment.call_args.args[1] == 4
    assert comment.call_args.args[2].startswith(orch_module.BOT_FIX_STOPPED_HEADER)


@pytest.mark.asyncio
async def test_auto_inspect_reads_issue_lists_once_per_repo(monkeypatch):
    """항목이 여러 개여도 열린·닫힌 이슈 목록은 저장소마다 한 번씩만 읽는다 (GitHub 요청 절약)"""
    from routers import inspection
    findings = [{"level": "주의", "text": f"항목{c} 문제"} for c in "가나다라마"]
    created, _, _ = await _auto(monkeypatch, _health("o/r", findings))
    assert len(created) == 5
    assert inspection.orchestrator.github.get_issues.call_count == 2


@pytest.mark.asyncio
async def test_conflicting_bot_pr_is_sent_for_fixing():
    """충돌한 봇 PR은 CI 결과가 없어도 고칠 대상에 넣는다 (한 작업이 조용히 멈춰 있던 문제)"""
    gh = _pr_gh(_stale_repo((18, "dependabot[bot]")), {18: "dependabot/npm/vitest"})
    gh.get_pr_info = Mock(return_value={"branch": "dependabot/npm/vitest", "head_sha": "s", "mergeable": False})
    _, _, _, failing = await fix.tidy_pulls(gh, "o/r")
    assert failing == [(18, "dependabot/npm/vitest", "conflict")]
    gh.get_ci_status.assert_not_called()


@pytest.mark.asyncio
async def test_bot_fix_start_message_names_the_real_cause():
    """봇 PR 수정 시작 안내가 원인(충돌·CI 실패)에 맞게 나온다"""
    orch = Orchestrator()

    async def fake_run(self, *a, **k):
        from delivery import DeliveryResult
        return DeliveryResult(True, "병합")

    for reason, expected in (("conflict", "기본 브랜치와 충돌해"), ("ci", "CI가 실패해")):
        with patch.object(orch, "get_agent", return_value=Mock(fix_pull_request=AsyncMock())), \
             patch("delivery.DeliveryPipeline.run", new=fake_run), \
             patch.object(orch.github, "add_comment") as comment:
            await orch._fix_bot_pull("o/r", 4, "b", reason)
        assert expected in comment.call_args_list[0].args[2]


@pytest.mark.asyncio
async def test_auto_inspect_does_not_register_while_new_project_is_being_set_up(monkeypatch):
    """새 프로젝트 준비 중에는 CI 없음 같은 항목을 이슈로 만들지 않는다 (뼈대 PR과 겹치는 CI를 따로 올려 충돌하지 않게)"""
    import project_flow
    findings = [{"level": "경고", "text": "main 브랜치에 CI 검사가 없습니다 (자동 병합의 안전장치가 없음)"}]
    plan = [{"number": 1, "body": project_flow.plan_body({}, "")}]
    created, create, _ = await _auto(monkeypatch, _health("o/r", findings), open_issues=plan)
    assert created == [] and not create.await_count


def test_snapshot_of_brand_new_repo_without_any_pull_requests():
    """PR이 하나도 없는 새 저장소에서도 상태를 읽는다 (PyGithub 목록을 [:30]으로 자르면 IndexError: test-repo에서 발생)"""
    from datetime import datetime, timezone
    from git_client.client import GitHubClient

    class EmptyPaged:
        def __iter__(self):
            return iter([])

        def __getitem__(self, index):
            raise IndexError("list index out of range")

    gh = GitHubClient()
    gh._check_rate_limit = lambda: None
    gh.get_ci_status = Mock(return_value={"ci": "none", "review": "none", "failures": []})
    gh._dependabot_alerts = Mock(return_value=None)
    repo = Mock(default_branch="main", html_url="u", pushed_at=datetime.now(timezone.utc))
    repo.get_pulls = Mock(return_value=EmptyPaged())
    repo.get_latest_release = Mock(return_value=None)
    repo.get_contents = Mock(return_value=None)
    gh.client = Mock(get_repo=Mock(return_value=repo))
    snap = gh.repo_snapshot("o/new")
    assert snap["open_pulls"] == [] and snap["latest_pull"] is None


@pytest.mark.asyncio
async def test_auto_inspect_leaves_repo_alone_while_roadmap_items_are_open(monkeypatch):
    """ROADMAP 작업 이슈가 열려 있으면(계획 이슈는 닫힘) 점검 이슈도 봇 PR 정리도 하지 않는다 (작업 사이에 끼어들지 않게)"""
    from routers import inspection
    findings = [{"level": "심각", "text": "의존성 보안 경고 높음 이상 1건"}]
    item = [{"number": 9, "body": "<!-- plan-item: parent=1 order=2 -->\n작업"}]
    created, create, _ = await _auto(monkeypatch, _health("o/r", findings), open_issues=item)
    assert created == [] and not create.await_count
    inspection.inspection_fix.tidy_pulls.assert_not_awaited()
