"""저장소 위생: 기기마다 만드는 폴더(venv·node_modules)가 링크로라도 커밋되지 않게 한다.
v1.3.0에서 worktree용 venv 링크가 커밋돼, 원래 폴더에서 pull하자 진짜 venv가 지워지고 서버의 GitHub 호출이 모두 실패했다"""

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _tracked() -> list:
    try:
        out = subprocess.run(["git", "ls-files", "-s"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git 저장소가 아니다")
    # 줄 형식: <모드> <해시> <단계>\t<경로>
    return [(line.split()[0], line.split("\t", 1)[1]) for line in out.splitlines() if "\t" in line]


def test_local_env_folders_are_not_tracked():
    bad = [path for _, path in _tracked() if Path(path).name in ("venv", ".venv", "node_modules") or "/node_modules/" in path or "/venv/" in path]
    assert bad == []


def test_gitignore_blocks_links_too():
    # `venv/`처럼 슬래시가 붙은 패턴은 폴더만 막고 같은 이름의 링크는 막지 못한다
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "venv" in lines and "node_modules" in lines


def test_gitignore_keeps_each_pattern_on_its_own_line():
    # `.env.*.localtest-results/`처럼 두 줄이 붙으면 둘 다 막지 못한다. 서버가 만드는 폴더도 링크까지 막는다
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env.*.local" in lines and "test-results/" in lines
    assert {"__pycache__", "logs", "workspaces", "workspaces-designer", "/*.png"} <= set(lines)
