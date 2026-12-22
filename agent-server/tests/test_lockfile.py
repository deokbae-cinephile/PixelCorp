"""package.json이 바뀌면 커밋 전에 잠금 파일을 다시 만드는지 (모델은 잠금 파일을 못 만든다)"""
import subprocess
from pathlib import Path
from unittest.mock import patch

import workspace


def _repo(tmp_path: Path) -> Path:
    for cmd in (["git", "init", "-q"], ["git", "config", "user.email", "t@t"], ["git", "config", "user.name", "t"]):
        subprocess.run(cmd, cwd=tmp_path, check=True)
    (tmp_path / "package.json").write_text('{"dependencies": {}}')
    (tmp_path / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    return tmp_path


def _fake_pnpm(calls, write=None, envs=None):
    real_run = workspace._run
    envs = envs if envs is not None else []

    def run(cmd, cwd, env=None):
        if cmd[0] == "pnpm":
            calls.append(cmd)
            envs.append(env)
            if write:
                (Path(cwd) / "pnpm-lock.yaml").write_text(write)
            return ""
        return real_run(cmd, cwd, env)
    return run


def test_out_of_sync_lockfile_is_refreshed_without_scripts(tmp_path):
    """앞 커밋에서 package.json만 바뀐 PR도 맞춘다 (잠금 파일이 바뀌면 그 이름을 돌려준다)"""
    repo = _repo(tmp_path)
    calls = []
    with patch.object(workspace, "_run", side_effect=_fake_pnpm(calls, write="lockfileVersion: '9.0'\nx: 1\n")):
        assert workspace.refresh_lockfile(repo) == "pnpm-lock.yaml"
    # 설치 스크립트와 저장소의 .pnpmfile.cjs는 실행하지 않는다
    assert calls == [["pnpm", "install", "--lockfile-only", "--ignore-scripts", "--ignore-pnpmfile"]]


def test_bun_잠금_파일도_스크립트_없이_다시_만든다(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {}}')
    (tmp_path / "bun.lock").write_text("{}\n")
    calls = []
    with patch.object(workspace, "_run", side_effect=lambda cmd, cwd, env=None: calls.append(cmd) or ""):
        workspace.refresh_lockfile(tmp_path)
    assert calls[0] == ["bun", "install", "--lockfile-only", "--ignore-scripts"]


def test_lockfile_already_in_sync_returns_none(tmp_path):
    repo = _repo(tmp_path)
    with patch.object(workspace, "_run", side_effect=_fake_pnpm([])):
        assert workspace.refresh_lockfile(repo) is None


def test_lockfile_failure_does_not_block_commit(tmp_path):
    repo = _repo(tmp_path)
    real_run = workspace._run

    def failing(cmd, cwd, env=None):
        if cmd[0] == "pnpm":
            raise workspace.WorkspaceError("네트워크 오류")
        return real_run(cmd, cwd)

    with patch.object(workspace, "_run", side_effect=failing):
        assert workspace.refresh_lockfile(repo) is None


import pytest
from unittest.mock import AsyncMock, Mock


@pytest.mark.asyncio
async def test_fix_pull_request_pushes_lockfile_only_without_llm(tmp_path):
    """CI가 실패했고 잠금 파일만 맞추면 되는 PR은 모델을 부르지 않고 바로 푸시한다"""
    from agents.development import DevelopmentAgent
    llm = Mock(chat=AsyncMock())
    agent = DevelopmentAgent(llm, Mock(get_issue=Mock(return_value={"title": "t", "body": ""})))
    agent.workspace = Mock()
    with patch.object(agent, "_checkout_for_fix", return_value=tmp_path), \
         patch("agents.development.refresh_lockfile", return_value="pnpm-lock.yaml"):
        ok = await agent.fix_pull_request("o/r", "agent/issue-7-x", 7, ["verify 실패"], [])
    assert ok is True
    llm.chat.assert_not_awaited()
    agent.workspace.push_branch.assert_called_once()



def test_subfolder_package_lockfile_is_refreshed(tmp_path):
    """frontend/처럼 하위 폴더에 있는 패키지의 잠금 파일도 맞춘다"""
    for cmd in (["git", "init", "-q"], ["git", "config", "user.email", "t@t"], ["git", "config", "user.name", "t"]):
        subprocess.run(cmd, cwd=tmp_path, check=True)
    sub = tmp_path / "frontend"
    sub.mkdir()
    (sub / "package.json").write_text("{}")
    (sub / "pnpm-lock.yaml").write_text("a: 1\n")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    calls = []
    with patch.object(workspace, "_run", side_effect=_fake_pnpm(calls, write="a: 2\n")):
        assert workspace.refresh_lockfile(tmp_path) == "frontend/pnpm-lock.yaml"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_shortcut_not_used_when_review_feedback_exists(tmp_path):
    """리뷰 지적이 함께 있으면 잠금 파일 지름길을 쓰지 않고 모델로 고친다 (지적을 건너뛰지 않게)"""
    from agents.development import DevelopmentAgent
    llm = Mock(chat=AsyncMock(return_value=""))
    agent = DevelopmentAgent(llm, Mock(get_issue=Mock(return_value={"title": "t", "body": ""}), get_comments=Mock(return_value=[]),
                                       get_agents_md=Mock(return_value="")))
    agent.workspace = Mock()
    with patch.object(agent, "_checkout_for_fix", return_value=tmp_path), \
         patch("agents.development.refresh_lockfile", return_value="pnpm-lock.yaml") as refresh:
        await agent.fix_pull_request("o/r", "b", 7, ["verify 실패"], [{"path": "a.ts", "line": 1, "body": "고치세요"}])
    refresh.assert_not_called()
    llm.chat.assert_awaited()


@pytest.mark.asyncio
async def test_shortcut_push_failure_returns_false(tmp_path):
    """지름길의 푸시가 실패하면 예외 대신 False로 알려 PR 감시가 수정 실패로 처리한다"""
    from agents.development import DevelopmentAgent
    agent = DevelopmentAgent(Mock(chat=AsyncMock()), Mock(get_issue=Mock(return_value={"title": "t", "body": ""})))
    agent.workspace = Mock(push_branch=Mock(side_effect=RuntimeError("network")))
    with patch.object(agent, "_checkout_for_fix", return_value=tmp_path), \
         patch("agents.development.refresh_lockfile", return_value="pnpm-lock.yaml"):
        assert await agent.fix_pull_request("o/r", "b", 7, ["verify 실패"], []) is False


def test_package_manager_config_files_are_protected():
    """패키지 매니저가 실행할 수 있는 설정 파일은 모델이 쓰지 못한다"""
    import policy
    for path in (".pnpmfile.cjs", "frontend/.pnpmfile.cjs", ".yarnrc.yml", "apps/web/.yarnrc"):
        ok, _ = policy.validate_changes([{"path": path, "content": "x"}])
        assert not ok, path



def test_lockfile_commands_skip_repository_yarn_path(tmp_path):
    """잠금 파일을 맞출 때 YARN_IGNORE_PATH=1로 저장소 .yarnrc의 yarn-path 실행을 막는다"""
    repo = _repo(tmp_path)
    envs = []
    with patch.object(workspace, "_run", side_effect=_fake_pnpm([], envs=envs)):
        workspace.refresh_lockfile(repo)
    assert envs == [{"YARN_IGNORE_PATH": "1"}]


@pytest.mark.asyncio
async def test_ci_creation_request_is_not_taken_by_lockfile_shortcut(tmp_path):
    """CI가 없어 워크플로를 만들어 달라는 요청은 잠금 파일 지름길로 끝내지 않고 모델에게 보낸다"""
    from agents.development import DevelopmentAgent
    from delivery import NO_CI_MARKER
    llm = Mock(chat=AsyncMock(return_value=""))
    agent = DevelopmentAgent(llm, Mock(get_issue=Mock(return_value={"title": "t", "body": ""}), get_comments=Mock(return_value=[]),
                                       get_agents_md=Mock(return_value="")))
    agent.workspace = Mock()
    with patch.object(agent, "_checkout_for_fix", return_value=tmp_path), \
         patch.object(agent, "_project_overview", return_value=""), \
         patch("agents.development.refresh_lockfile", return_value="pnpm-lock.yaml") as refresh:
        await agent.fix_pull_request("o/r", "b", 7, [f"{NO_CI_MARKER} CI가 없어요"], [])
    refresh.assert_not_called()
    llm.chat.assert_awaited()


def test_yarn_release_files_are_protected():
    import policy
    for path in (".yarn/releases/yarn-1.22.22.cjs", "frontend/.yarn/plugins/x.cjs"):
        ok, _ = policy.validate_changes([{"path": path, "content": "x"}])
        assert not ok, path
