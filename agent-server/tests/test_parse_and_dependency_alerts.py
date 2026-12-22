"""개발 에이전트 응답 파싱의 관용성, 읽지 못한 응답 기록, 의존성 보안 경고 자동 처리"""
import os
from unittest.mock import Mock

import pytest

import inspection_fix as fix
from agents.development import DevelopmentAgent


def _parse(text):
    return DevelopmentAgent(Mock(), Mock())._parse_changes(text)


def test_parses_spaced_markers_backticked_path_and_fenced_content():
    text = "설명\n=== FILE: `.github/dependabot.yml` ===\n```yaml\nversion: 2\n```\n=== END_FILE ===\n"
    assert _parse(text) == [{"path": ".github/dependabot.yml", "content": "version: 2\n"}]


def test_ignores_example_blocks_inside_thinking():
    text = "<think>===FILE: x.py===\nprint(1)\n===END_FILE===</think>\n===FILE: a.py===\nok\n===END_FILE==="
    assert [c["path"] for c in _parse(text)] == ["a.py"]


def test_unparsed_response_is_saved_for_diagnosis():
    path = DevelopmentAgent._save_unparsed("o/r", 3, "형식이 다른 응답")
    assert os.path.exists(path) and open(path, encoding="utf-8").read() == "형식이 다른 응답"


def test_dependency_alert_items_are_handled_by_dependabot():
    assert fix.kind_of(fix.finding_key("의존성 보안 경고 보통 14건")) == "dependency_alerts"


HEALTHY = {"repo": "o/r", "ci": "success", "dependabot_alerts": {}, "dependabot_config": True,
           "changelog_version": "0.1.0", "release": "v0.1.0", "open_pulls": []}
ALERTS = {**HEALTHY, "dependabot_alerts": {"medium": 14}}


@pytest.mark.asyncio
async def test_enables_security_updates_and_hands_off():
    gh = Mock(repo_snapshot=Mock(return_value=ALERTS), security_updates_enabled=Mock(return_value=False), enable_security_updates=Mock())
    outcome, note = await fix.handle_start(gh, "o/r", "의존성 보안 경고 보통 N건")
    gh.enable_security_updates.assert_called_once_with("o/r")
    assert outcome == fix.HANDED_OFF and "보안 업데이트를 켰어요" in note


@pytest.mark.asyncio
async def test_existing_dependabot_prs_are_left_to_auto_merge():
    snap = {**ALERTS, "open_pulls": [{"number": 20, "author": "dependabot[bot]", "created_at": "2026-12-15T00:00:00+00:00"}]}
    gh = Mock(repo_snapshot=Mock(return_value=snap), security_updates_enabled=Mock(return_value=True))
    outcome, note = await fix.handle_start(gh, "o/r", "의존성 보안 경고 보통 N건")
    assert outcome == fix.HANDED_OFF and "#20" in note


@pytest.mark.asyncio
async def test_no_fix_pr_with_updates_on_needs_the_boss():
    fix._security_enabled_at.clear()
    gh = Mock(repo_snapshot=Mock(return_value=ALERTS), security_updates_enabled=Mock(return_value=True))
    outcome, _ = await fix.handle_start(gh, "o/r", "의존성 보안 경고 보통 N건")
    assert outcome == fix.MANUAL


@pytest.mark.asyncio
async def test_dependency_issue_already_in_development_is_handed_off_without_llm():
    """기획·개발 단계에서 다시 시작된 점검 이슈도 모델에게 넘기지 않고 Dependabot에 맡긴 뒤 닫는다"""
    from unittest.mock import AsyncMock, patch
    from orchestrator import Orchestrator, Stage, Task
    orch = Orchestrator()
    task = Task(stage=Stage.DEVELOPMENT, issue_number=15, repo_owner="o", repo_name="r")
    agent = AsyncMock()
    issue = {"number": 15, "body": "<!-- inspection: 의존성 보안 경고 보통 N건 -->", "labels": ["stage/development"]}
    with patch.object(orch.github, "get_issue", return_value=issue), \
         patch.object(orch.github, "repo_snapshot", return_value=ALERTS), \
         patch.object(orch.github, "security_updates_enabled", return_value=False), \
         patch.object(orch.github, "enable_security_updates"), \
         patch.object(orch.github, "add_comment") as comment, \
         patch.object(orch.github, "replace_label_group") as replace, \
         patch.object(orch.github, "set_issue_state"), \
         patch.object(orch, "get_agent", return_value=agent), \
         patch("websocket.manager.broadcast", new=AsyncMock()):
        await orch._execute_task(task)
    agent.execute.assert_not_awaited()
    replace.assert_called_once_with("o/r", 15, "stage/", "stage/closed")
    assert fix.HANDED_OFF_HEADER in comment.call_args.args[2]



@pytest.mark.asyncio
async def test_right_after_enabling_other_alert_issues_wait_for_dependabot():
    """보안 업데이트를 켠 직후 같은 저장소의 다른 경고 이슈는 PR이 아직 없어도 대표에게 올리지 않는다 (CineHouse #14·#15)"""
    fix._security_enabled_at.clear()
    both = {**HEALTHY, "dependabot_alerts": {"medium": 14, "low": 1}}
    gh = Mock(repo_snapshot=Mock(return_value=both), security_updates_enabled=Mock(side_effect=[False, True]), enable_security_updates=Mock())
    first, _ = await fix.handle_start(gh, "o/r", "의존성 보안 경고 낮음 N건")
    second, note = await fix.handle_start(gh, "o/r", "의존성 보안 경고 보통 N건")
    assert first == second == fix.HANDED_OFF and "최근에 켰어요" in note


def test_enabled_time_survives_restart():
    """보안 업데이트를 켠 시각은 파일에 남아, 서버를 다시 켜도 24시간 유예가 이어진다"""
    fix._security_enabled_at.clear()
    fix._mark_enabled("o/r")
    assert "o/r" in fix._load_enabled()
