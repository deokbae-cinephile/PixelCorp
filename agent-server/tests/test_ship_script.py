"""scripts/ship.sh의 리뷰 확인: CodeRabbit 봇의 리뷰가 있을 때만 병합한다 (가짜 gh로 실행)"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SHIP = Path(__file__).resolve().parents[2] / "scripts" / "ship.sh"

# 가짜 gh: 부른 명령을 기록하고, pr view는 FAKE_REVIEWS(JSON)에 -q 식을 jq로 적용해 돌려준다
FAKE_GH = r"""#!/bin/bash
echo "$*" >> "$FAKE_LOG"
case "$1 $2" in
  "pr checks") printf 'backend\tpass\t1s\thttps://x\t\n' ;;
  "pr view")
    [ -n "$FAKE_FAIL" ] && exit 1
    q=""; while [ $# -gt 0 ]; do [ "$1" = "-q" ] && q="$2"; shift; done
    echo "$FAKE_REVIEWS" | jq -r "$q" ;;
esac
exit 0
"""


FAKE_GIT = r"""#!/bin/bash
real="${REAL_GIT:-/usr/bin/git}"
if [ -n "$REAL_GIT" ]; then
  case "$1 $2" in
    "checkout -q"|"pull -q") exit 0 ;;
    "rev-parse HEAD") echo 0000000; exit 0 ;;
    "branch -D") exit 0 ;;
  esac
fi
exec "$real" "$@"
"""


def _project(tmp_path: Path) -> Path:
    """ship.sh를 돌릴 작은 저장소 (CHANGELOG에 9.9.9 절, origin은 가짜 주소)"""
    root = tmp_path / "proj"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(SHIP, root / "scripts" / "ship.sh")
    (root / "CHANGELOG.md").write_text("# Changelog\n\n## 9.9.9 - 2026-12-22\n- 바뀐 것\n", encoding="utf-8")
    for cmd in (["init", "-q", "-b", "main"], ["remote", "add", "origin", "https://github.com/o/r.git"]):
        subprocess.run(["git", *cmd], cwd=root, check=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    # 가짜 git: REAL_GIT이 있을 때만 쓴다(병합 뒤 checkout·pull은 성공으로 넘기고 나머지는 진짜 git)
    (bin_dir / "git").write_text(FAKE_GIT)
    (bin_dir / "git").chmod(0o755)
    return root


def _ship(tmp_path: Path, reviews=None, fail: bool = False, extra_env=None):
    root = _project(tmp_path)
    log = tmp_path / "gh.log"
    log.touch()
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "FAKE_LOG": str(log),
           "FAKE_REVIEWS": json.dumps({"reviews": reviews or []})}
    if fail:
        env["FAKE_FAIL"] = "1"
    env.update(extra_env or {})
    result = subprocess.run(["bash", "scripts/ship.sh", "fix/x", "9.9.9"], cwd=root, env=env, capture_output=True, text=True)
    return result, log.read_text()


pytestmark = pytest.mark.skipif(shutil.which("jq") is None, reason="jq가 없으면 가짜 gh가 -q 식을 적용할 수 없다")


def test_리뷰가_없으면_병합하지_않는다(tmp_path):
    result, calls = _ship(tmp_path)
    assert result.returncode != 0
    assert "CodeRabbit 리뷰가 없습니다" in result.stderr
    assert "pr merge" not in calls and "release create" not in calls


def test_CodeRabbit_봇이_리뷰했으면_병합한다(tmp_path):
    _result, calls = _ship(tmp_path, [{"author": {"login": "coderabbitai"}, "state": "COMMENTED"}])
    assert "pr merge fix/x" in calls


def test_이름만_비슷한_다른_계정의_리뷰는_인정하지_않는다(tmp_path):
    result, calls = _ship(tmp_path, [{"author": {"login": "coderabbit-reviewer"}, "state": "APPROVED"}])
    assert result.returncode != 0
    assert "pr merge" not in calls


def test_리뷰_조회에_실패하면_병합하지_않는다(tmp_path):
    result, calls = _ship(tmp_path, fail=True)
    assert result.returncode != 0
    assert "pr merge" not in calls and "release create" not in calls


def test_릴리스_뒤에_버전_백업을_돌린다(tmp_path):
    """.env의 RELEASE_BACKUP_SCRIPT가 있으면 릴리스 직후 그 백업을 돌린다 (없으면 건너뛴다)"""
    real_git = shutil.which("git")
    root = tmp_path / "proj"
    # 가짜 git: 병합 뒤 main 최신화(원격이 가짜라 실패함)만 성공으로 넘기고 나머지는 진짜 git
    bin_dir = tmp_path / "bin"
    marker = tmp_path / "backup-ran"
    backup = tmp_path / "backup.sh"
    backup.write_text(f"#!/bin/bash\ntouch {marker}\necho DONE\n")
    backup.chmod(0o755)
    result, calls = _ship(tmp_path, [{"author": {"login": "coderabbitai"}, "state": "COMMENTED"}],
                          extra_env={"RELEASE_BACKUP_SCRIPT": str(backup), "REAL_GIT": real_git})
    assert "release create v9.9.9" in calls
    assert marker.exists() and "DONE" in result.stdout
