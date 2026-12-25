"""WorkspaceManager 테스트: 실제 git으로 로컬 저장소 두 개(원격 역할 + 작업 사본)를 만들어 검사한다. 네트워크는 쓰지 않는다."""

import os
import subprocess
from pathlib import Path

import pytest

from workspace import WorkspaceError, WorkspaceManager


def git(cwd: Path, *args: str) -> str:
    """테스트 준비용 git 실행 (커밋 작성자는 환경변수로 지정해 전역 설정에 기대지 않는다)"""
    env = {
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(cwd),
    }
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def manager(tmp_path, monkeypatch):
    """원격(bare)에서 복제한 작업 사본이 {root}/owner/repo 에 있는 상태"""
    for key, value in {
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
    }.items():
        monkeypatch.setenv(key, value)

    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    seed.mkdir()
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    git(seed, "init", "-q", "-b", "main")
    (seed / "README.md").write_text("처음\n")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "init")
    git(seed, "remote", "add", "origin", str(remote))
    git(seed, "push", "-q", "origin", "main")

    root = tmp_path / "workspaces"
    (root / "owner").mkdir(parents=True)
    git(tmp_path, "clone", "-q", str(remote), str(root / "owner" / "repo"))
    return WorkspaceManager(root=str(root))


def test_이미_받은_저장소는_최신화한다(manager):
    path = manager.ensure_repo("owner", "repo")
    assert (path / "README.md").exists()


def test_전역_git_작성자_설정이_없어도_토큰_계정으로_커밋한다(manager, monkeypatch, tmp_path):
    # 작성자는 GITHUB_TOKEN 계정에서 읽는다 (다른 사람이 써도 자기 계정으로 커밋되게, v3.1.0)
    import workspace
    monkeypatch.setattr(workspace, "_author_cache", {"t": ("someone", "42+someone@users.noreply.github.com")})
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.delenv("AGENT_GIT_NAME", raising=False)
    monkeypatch.delenv("AGENT_GIT_EMAIL", raising=False)
    # 실제 서버처럼 환경변수와 전역 설정에 작성자가 없는 상태를 만든다
    for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("HOME", str(tmp_path))

    path = manager.ensure_repo("owner", "repo")
    manager.create_branch(path, "agent/issue-3-identity")
    (path / "a.txt").write_text("x\n")
    manager.commit_changes(path, "docs: 테스트")

    assert git(path, "log", "-1", "--format=%an <%ae>").strip() == "someone <42+someone@users.noreply.github.com>"


def test_작성자를_직접_정하면_그_값을_쓰고_계정을_모르면_기본_작성자를_쓴다(monkeypatch):
    import workspace
    monkeypatch.setattr(workspace, "_author_cache", {})
    monkeypatch.setenv("GITHUB_TOKEN", "")
    monkeypatch.delenv("AGENT_GIT_NAME", raising=False)
    monkeypatch.delenv("AGENT_GIT_EMAIL", raising=False)
    assert workspace.commit_author() == workspace.FALLBACK_AUTHOR
    monkeypatch.setenv("AGENT_GIT_NAME", "me")
    monkeypatch.setenv("AGENT_GIT_EMAIL", "me@example.com")
    assert workspace.commit_author() == ("me", "me@example.com")


def test_브랜치를_만들고_커밋하고_지운다(manager):
    path = manager.ensure_repo("owner", "repo")

    manager.create_branch(path, "agent/issue-3-test")
    assert manager.get_current_branch(path) == "agent/issue-3-test"

    (path / "docs").mkdir()
    (path / "docs" / "ROADMAP.md").write_text("# 로드맵\n")
    commit = manager.commit_changes(path, "docs: 로드맵 추가")
    assert len(commit) == 40

    # 같은 이름으로 다시 만들면 기존 브랜치로 이동한다
    manager.create_branch(path, "agent/issue-3-test")
    git(path, "checkout", "-q", "main")
    manager.delete_branch(path, "agent/issue-3-test")
    assert "agent/issue-3-test" not in git(path, "branch")


def test_default_branch_follows_origin_head(tmp_path):
    """기본 브랜치가 main이 아닌 저장소(master)도 원격 기본 브랜치를 따라간다"""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "master", str(origin))
    work = tmp_path / "w"
    git(tmp_path, "clone", "-q", str(origin), str(work))
    git(work, "commit", "-q", "--allow-empty", "-m", "init")
    git(work, "push", "-q", "origin", "master")
    clone = tmp_path / "c"
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    assert WorkspaceManager.default_branch(clone) == "master"


def _remote_main_change(tmp_path, name: str, text: str):
    """다른 사본에서 main을 고쳐 원격에 올린다 (보관 브랜치가 갈라진 뒤 다른 이슈가 병합된 상황)"""
    other = tmp_path / f"other-{name}"
    git(tmp_path, "clone", "-q", str(tmp_path / "remote.git"), str(other))
    (other / name).write_text(text)
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "main 변경")
    git(other, "push", "-q", "origin", "main")


def test_이어_가기_전에_최신_기본_브랜치를_합친다(manager, tmp_path):
    path = manager.ensure_repo("owner", "repo")
    manager.create_branch(path, "agent/issue-3-paused")
    (path / "a.txt").write_text("보관한 작업\n")
    manager.commit_changes(path, "wip")
    _remote_main_change(tmp_path, "b.txt", "높음 이슈 변경\n")

    assert manager.merge_default(path) == []
    assert (path / "b.txt").read_text() == "높음 이슈 변경\n"


def test_합칠_때_충돌하면_충돌_파일을_돌려주고_해결_뒤_병합_커밋으로_남긴다(manager, tmp_path):
    """끼어들기 리허설(rehearsal-1217 #14): 보관 브랜치와 높음 이슈가 같은 파일을 고쳐 PR이 충돌로 멈췄다"""
    path = manager.ensure_repo("owner", "repo")
    manager.create_branch(path, "agent/issue-3-paused")
    (path / "README.md").write_text("보관한 작업\n")
    manager.commit_changes(path, "wip")
    _remote_main_change(tmp_path, "README.md", "높음 이슈 변경\n")

    assert manager.merge_default(path) == ["README.md"]
    assert "<<<<<<<" in (path / "README.md").read_text()
    # 개발자가 충돌을 해결하면 평소처럼 커밋해 병합 커밋이 된다
    (path / "README.md").write_text("둘 다 반영\n")
    manager.commit_changes(path, "feat: 이어서 완료")
    assert len(git(path, "log", "-1", "--format=%P").split()) == 2


def test_합치기를_취소하면_충돌_표시가_사라진다(manager, tmp_path):
    path = manager.ensure_repo("owner", "repo")
    manager.create_branch(path, "agent/issue-3-paused")
    (path / "README.md").write_text("보관한 작업\n")
    manager.commit_changes(path, "wip")
    _remote_main_change(tmp_path, "README.md", "높음 이슈 변경\n")
    assert manager.merge_default(path) == ["README.md"]
    manager.abort_merge(path)
    assert (path / "README.md").read_text() == "보관한 작업\n"


def test_실패한_시도가_남긴_병합_상태를_정리하고_최신화한다(manager, tmp_path):
    """충돌 해결이 도중에 실패하면 작업 폴더가 병합 중으로 남아 다음 시도의 checkout이 실패했다 (리허설)"""
    path = manager.ensure_repo("owner", "repo")
    manager.create_branch(path, "agent/issue-3-paused")
    (path / "README.md").write_text("보관한 작업\n")
    manager.commit_changes(path, "wip")
    _remote_main_change(tmp_path, "README.md", "높음 이슈 변경\n")
    assert manager.merge_default(path) == ["README.md"]

    manager.ensure_repo("owner", "repo")
    assert manager.get_current_branch(path) == "main"
    assert (path / "README.md").read_text() == "높음 이슈 변경\n"


def test_끊긴_작업이_남긴_수정_파일을_버리고_최신화한다(manager, tmp_path):
    """작업을 중간에 끊으면 커밋하지 않은 변경이 남아 다음 이슈의 git pull이 막혔다"""
    path = manager.ensure_repo("owner", "repo")
    (path / "README.md").write_text("끊긴 작업의 변경\n")
    (path / "leftover.txt").write_text("끊긴 작업이 만든 파일\n")
    _remote_main_change(tmp_path, "README.md", "원격의 새 내용\n")

    manager.ensure_repo("owner", "repo")
    assert (path / "README.md").read_text() == "원격의 새 내용\n"
    assert not (path / "leftover.txt").exists()


def test_강제_종료로_남은_git_잠금이_다음_작업을_막지_않는다(manager):
    path = manager.ensure_repo("owner", "repo")
    lock = path / ".git" / "index.lock"
    lock.touch()
    # 서버가 켜지기 전에 생긴 잠금
    os.utime(lock, (0, 0))
    assert manager.ensure_repo("owner", "repo") == path
    assert not lock.exists()


def test_도는_중인_git_명령의_잠금은_지우지_않는다(manager):
    path = manager.ensure_repo("owner", "repo")
    (path / "README.md").write_text("다른 작업이 쓰는 중\n")
    (path / ".git" / "index.lock").touch()
    with pytest.raises(WorkspaceError):
        manager.ensure_repo("owner", "repo")
    assert (path / ".git" / "index.lock").exists() and (path / "README.md").read_text() == "다른 작업이 쓰는 중\n"
