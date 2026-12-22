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
  "pr checks")
    # FAKE_CHECKS가 있으면 그 내용(빈 값 포함)을, 없으면 backend 통과 한 줄을 낸다. FAKE_CHECKS_RC는 종료 코드
    if [ -n "${FAKE_CHECKS+x}" ]; then printf '%b' "$FAKE_CHECKS"; else printf 'backend\tpass\t1s\thttps://x\t\n'; fi
    [ -n "$FAKE_CODERABBIT" ] && printf 'CodeRabbit\t%s\t2m\thttps://x\t\n' "$FAKE_CODERABBIT"
    exit "${FAKE_CHECKS_RC:-0}" ;;
  "pr diff") printf '%b' "${FAKE_DIFF:-src/a.ts\n}" ;;
  "pr view")
    [ -n "$FAKE_FAIL" ] && exit 1
    q=""; while [ $# -gt 0 ]; do [ "$1" = "-q" ] && q="$2"; shift; done
    echo "$FAKE_REVIEWS" | jq -r "$q" ;;
esac
exit 0
"""


FAKE_GIT = r"""#!/bin/bash
real="${REAL_GIT:-/usr/bin/git}"
# PR 내용 검사용: fetch는 성공으로 넘기고, ls-tree는 FAKE_TREE(모드·종류·해시·탭·경로 줄)를 낸다
case "$1" in
  fetch) exit 0 ;;
  ls-tree) printf '%b' "${FAKE_TREE:-100644 blob 1111\tsrc/a.ts\n}"; exit 0 ;;
esac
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


def _ship(tmp_path: Path, reviews=None, fail: bool = False, extra_env=None, env_file=None):
    root = _project(tmp_path)
    if env_file is not None:
        (root / "agent-server").mkdir(exist_ok=True)
        (root / "agent-server" / ".env").write_text(env_file + "\n")
    log = tmp_path / "gh.log"
    log.touch()
    # 다른 테스트가 실제 .env를 읽어 남긴 백업 경로가 새면 테스트가 진짜 백업을 돌린다 (전체 실행에서만 실패했다)
    base = {k: v for k, v in os.environ.items() if k != "RELEASE_BACKUP_SCRIPT"}
    env = {**base, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "FAKE_LOG": str(log),
           "FAKE_REVIEWS": json.dumps({"reviews": reviews or [], "headRefOid": "abc123"})}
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


def _ship_with_backup(tmp_path, backup_body: str, env_line: str = None):
    """백업 스크립트를 만들고 ship.sh를 끝까지 돌린다. env_line이 있으면 .env에 적고, 없으면 환경변수로 넘긴다"""
    backup = tmp_path / "backup.sh"
    backup.write_text("#!/bin/bash\n" + backup_body)
    backup.chmod(0o755)
    root = tmp_path / "proj"
    extra = {"REAL_GIT": shutil.which("git")}
    if env_line is None:
        extra["RELEASE_BACKUP_SCRIPT"] = str(backup)
    result, _ = _ship(tmp_path, [{"author": {"login": "coderabbitai"}, "state": "COMMENTED"}], extra_env=extra,
                      env_file=(env_line or "").replace("{backup}", str(backup)) if env_line else None)
    return result


def test_백업이_실패하면_경고한다(tmp_path):
    """tail로 줄이면 백업 실패 코드가 사라져 경고 없이 넘어갔다 (CodeRabbit 지적)"""
    result = _ship_with_backup(tmp_path, "echo 진행 중\nexit 7\n")
    assert "백업이 실패했습니다" in result.stdout


def test_env의_따옴표_친_백업_경로도_읽는다(tmp_path):
    marker = tmp_path / "ran"
    result = _ship_with_backup(tmp_path, f"touch {marker}\necho DONE\n", env_line='RELEASE_BACKUP_SCRIPT="{backup}"')
    assert marker.exists(), result.stdout + result.stderr


def test_지적이_없어_리뷰_대신_검사만_통과해도_리뷰를_받은_것으로_본다(tmp_path):
    """CodeRabbit은 지적이 없으면 정식 리뷰 없이 코멘트와 검사 통과만 남긴다 (PR #5: 병합이 막혔다)"""
    _result, calls = _ship(tmp_path, [], extra_env={"FAKE_CODERABBIT": "pass"})
    assert "pr merge fix/x" in calls


def test_CodeRabbit_검사를_건너뛰었으면_리뷰가_없는_것이다(tmp_path):
    """리뷰를 요청하지 않아 건너뛴(skipping) 검사는 리뷰로 치지 않는다"""
    result, calls = _ship(tmp_path, [], extra_env={"FAKE_CODERABBIT": "skipping"})
    assert result.returncode != 0 and "pr merge" not in calls


REVIEWED = [{"author": {"login": "coderabbitai"}, "state": "COMMENTED"}]


def test_검사_조회에_실패하면_병합하지_않는다(tmp_path):
    """gh pr checks가 실패하면(출력 없음) CI 관문을 통과한 것으로 보지 않는다"""
    result, calls = _ship(tmp_path, REVIEWED, extra_env={"FAKE_CHECKS": "", "FAKE_CHECKS_RC": "1"})
    assert result.returncode != 0 and "pr merge" not in calls


def test_검사가_하나도_없으면_병합하지_않는다(tmp_path):
    result, calls = _ship(tmp_path, REVIEWED, extra_env={"FAKE_CHECKS": ""})
    assert result.returncode != 0 and "pr merge" not in calls


def test_CodeRabbit_검사만_통과했으면_병합하지_않는다(tmp_path):
    """통과한 필수 검사(CodeRabbit 제외)가 하나도 없으면 막는다"""
    result, calls = _ship(tmp_path, REVIEWED, extra_env={"FAKE_CHECKS": "", "FAKE_CODERABBIT": "pass"})
    assert result.returncode != 0 and "pr merge" not in calls


def test_필수_검사가_실패하면_병합하지_않는다(tmp_path):
    result, calls = _ship(tmp_path, REVIEWED, extra_env={"FAKE_CHECKS": "backend\\tfail\\t1s\\thttps://x\\t\\n", "FAKE_CHECKS_RC": "1"})
    assert result.returncode != 0 and "pr merge" not in calls


def test_CodeRabbit_검사가_진행_중이어도_리뷰가_있으면_병합한다(tmp_path):
    """종료 코드 8(진행 중)이 CodeRabbit 때문이면 필수 검사 통과로 본다"""
    _result, calls = _ship(tmp_path, REVIEWED, extra_env={"FAKE_CODERABBIT": "pending", "FAKE_CHECKS_RC": "8"})
    assert "pr merge fix/x" in calls


def test_머리_커밋을_지정해_병합한다(tmp_path):
    """검사한 커밋과 병합하는 커밋이 같아야 한다"""
    _result, calls = _ship(tmp_path, REVIEWED)
    assert "--match-head-commit abc123" in calls


def test_심볼릭_링크가_있으면_병합하지_않는다(tmp_path):
    tree = "100644 blob 1111\\tsrc/a.ts\\n120000 blob 2222\\tagent-server/venv\\n"
    result, calls = _ship(tmp_path, REVIEWED, extra_env={"FAKE_TREE": tree})
    assert result.returncode != 0 and "심볼릭 링크" in result.stderr
    assert "pr merge" not in calls


def test_node_modules가_머리_커밋에_있으면_병합하지_않는다(tmp_path):
    tree = "100644 blob 1111\\tfrontend/node_modules/x/index.js\\n"
    result, calls = _ship(tmp_path, REVIEWED, extra_env={"FAKE_TREE": tree})
    assert result.returncode != 0 and "node_modules" in result.stderr
    assert "pr merge" not in calls


def test_venv_링크를_지우는_정리_PR은_병합한다(tmp_path):
    """바뀐 파일 목록에는 지운 파일도 들어 있어 정리 PR까지 막았다. 머리 커밋에 없으면 통과다"""
    _result, calls = _ship(tmp_path, REVIEWED, extra_env={"FAKE_DIFF": "agent-server/venv\\n"})
    assert "pr merge fix/x" in calls


def test_필수_검사가_취소됐으면_병합하지_않는다(tmp_path):
    checks = "backend\\tpass\\t1s\\thttps://x\\t\\ne2e\\tcancel\\t1s\\thttps://x\\t\\n"
    result, calls = _ship(tmp_path, REVIEWED, extra_env={"FAKE_CHECKS": checks})
    assert result.returncode != 0 and "pr merge" not in calls


def test_venv_폴더가_머리_커밋에_있으면_병합하지_않는다(tmp_path):
    tree = "100644 blob 1111\\tagent-server/venv/bin/activate\\n"
    result, calls = _ship(tmp_path, REVIEWED, extra_env={"FAKE_TREE": tree})
    assert result.returncode != 0 and "pr merge" not in calls
