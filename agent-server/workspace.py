"""
PixelCorp 작업 공간 관리
에이전트가 코드를 수정할 로컬 저장소 사본을 준비·정리한다.
"""

import base64
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional, List

from logger import get_logger
from redact import redact

logger = get_logger("workspace")

# 계정을 알 수 없을 때(토큰 없음·GitHub 연결 실패) 쓰는 커밋 작성자
FALLBACK_AUTHOR = ("pixelcorp-agent", "pixelcorp-agent@users.noreply.github.com")
_author_cache: dict = {}


def commit_author() -> tuple:
    """에이전트 커밋의 작성자 (이름, 이메일).
    AGENT_GIT_NAME·AGENT_GIT_EMAIL을 정했으면 그 값, 아니면 GITHUB_TOKEN 계정의 이름과 GitHub noreply 주소(번호+이름@users.noreply.github.com)를 쓴다.
    noreply 주소는 실제 이메일을 드러내지 않고도 커밋이 계정에 연결된다. 계정은 한 번만 물어 기억한다"""
    name, email = os.getenv("AGENT_GIT_NAME"), os.getenv("AGENT_GIT_EMAIL")
    if name and email:
        return name, email
    token = os.getenv("GITHUB_TOKEN", "")
    if token not in _author_cache:
        try:
            from git_client.client import make_github
            user = make_github(token).get_user() if token else None
            _author_cache[token] = (user.login, f"{user.id}+{user.login}@users.noreply.github.com") if user else FALLBACK_AUTHOR
        except Exception as e:  # 작성자를 못 알아내도 커밋은 해야 하므로 기본 작성자로 진행한다
            logger.warning(f"GitHub 계정을 확인하지 못해 기본 작성자로 커밋합니다: {e}")
            return name or FALLBACK_AUTHOR[0], email or FALLBACK_AUTHOR[1]
    account = _author_cache[token]
    return name or account[0], email or account[1]


class WorkspaceError(Exception):
    """작업 공간 관련 오류"""
    pass


# 자식 프로세스에 넘기지 않는 환경변수 (패키지 매니저는 저장소 .npmrc의 ${이름}을 값으로 바꿔 다른 서버로 보낼 수 있다)
_SECRET_ENV = re.compile(r"TOKEN|SECRET|PASSWORD|CREDENTIAL|API_KEY")


def auth_env(token: str = "") -> dict:
    """git 명령 하나에만 넘기는 GitHub 자격 증명 (없으면 빈 값). 주소에 넣으면 명령 인자·.git/config·오류 문구에 남으므로
    환경변수 설정(GIT_CONFIG_*)의 헤더로 넘긴다. 주소를 못 박아 github.com이 아닌 서버에는 보내지 않는다"""
    token = token or os.getenv("GITHUB_TOKEN", "")
    if not token:
        return {}
    # 이미 정해 둔 GIT_CONFIG_* 설정 뒤에 덧붙인다
    n = int(os.getenv("GIT_CONFIG_COUNT") or 0)
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {"GIT_CONFIG_COUNT": str(n + 1), f"GIT_CONFIG_KEY_{n}": "http.https://github.com/.extraheader",
            f"GIT_CONFIG_VALUE_{n}": f"AUTHORIZATION: basic {basic}", "GIT_TERMINAL_PROMPT": "0"}


# 명령 하나의 제한 시간(초)
GIT_TIMEOUT = 300
# 서버가 켜진 시각 (이보다 먼저 생긴 git 잠금은 지난 서버가 남긴 것이다)
_STARTED = time.time()


def _run(cmd: list, cwd: Path, env: Optional[dict] = None) -> str:
    """서브프로세스 실행 (실패 시 stderr를 포함한 오류 발생). 비밀값을 뺀 현재 환경에 env를 덧붙인다"""
    result = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
        env={**{k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}, **(env or {})},
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:500]
        raise WorkspaceError(redact(f"명령 실패: {' '.join(cmd)}\n{detail}"))
    return result.stdout


# 잠금 파일 → 그 잠금 파일만 다시 만드는 명령. 모델은 package.json은 고쳐도 잠금 파일은 못 만들어,
# CI의 frozen-lockfile 설치가 실패한다(ERR_PNPM_OUTDATED_LOCKFILE). 설치 스크립트는 돌리지 않는다(모델이 고른 패키지)
LOCKFILE_COMMANDS = [
    # --ignore-pnpmfile: 저장소의 .pnpmfile.cjs(모델이 쓸 수 있는 코드)를 서버에서 실행하지 않는다
    ("pnpm-lock.yaml", ["pnpm", "install", "--lockfile-only", "--ignore-scripts", "--ignore-pnpmfile"]),
    ("package-lock.json", ["npm", "install", "--package-lock-only", "--ignore-scripts"]),
    ("yarn.lock", ["yarn", "install", "--ignore-scripts"]),
    ("bun.lock", ["bun", "install", "--lockfile-only", "--ignore-scripts"]),
]


def refresh_lockfile(repo_path: Path) -> Optional[str]:
    """잠금 파일을 package.json에 맞춘다 (바뀐 잠금 파일 경로를 쉼표로, 바뀐 것이 없으면 None).
    루트와 한 단계 아래 폴더(frontend/ 등)의 패키지를 본다. 앞 커밋에서 package.json이 바뀐 PR도 맞추도록 매번 돈다.
    실패해도 커밋은 막지 않는다: CI가 실패하면 PR 감시가 고치게 한다"""
    dirs = [repo_path] + sorted(p.parent for p in repo_path.glob("*/package.json") if "node_modules" not in p.parts)
    changed = []
    for pkg_dir in dirs:
        if not (pkg_dir / "package.json").exists():
            continue
        for lockfile, cmd in LOCKFILE_COMMANDS:
            if not (pkg_dir / lockfile).exists():
                continue
            rel = str((pkg_dir / lockfile).relative_to(repo_path))
            try:
                # YARN_IGNORE_PATH: 저장소 .yarnrc의 yarn-path(저장소 안 스크립트)로 실행을 넘기지 않고 서버의 yarn을 쓴다
                _run(cmd, pkg_dir, env={"YARN_IGNORE_PATH": "1"})
            except (WorkspaceError, OSError, subprocess.TimeoutExpired) as e:
                logger.warning(f"잠금 파일을 다시 만들지 못했습니다 ({rel}): {e}")
                break
            if _run(["git", "status", "--porcelain", "--", rel], repo_path).strip():
                changed.append(rel)
            break
    return ", ".join(changed) or None


class WorkspaceManager:
    """에이전트 작업 공간 관리자

    저장소별 로컬 사본을 {root}/{owner}/{repo} 경로에 유지한다.
    """

    def __init__(self, root: Optional[str] = None):
        self.root = Path(
            root or os.getenv("AGENT_WORKSPACE_ROOT") or (Path(__file__).resolve().parent.parent / "workspaces")
        )

    def ensure_repo(self, owner: str, name: str, token: str = "") -> Path:
        """저장소 클론 또는 최신화 (원격의 기본 브랜치 기준: main이 아닐 수도 있다)"""
        path = self.root / owner / name
        if path.exists() and (path / ".git").exists():
            self._clean_origin(path)
            self._drop_dead_lock(path / ".git" / "index.lock")
            # 충돌 해결이 도중에 실패해 병합 중으로 남았으면 먼저 취소한다 (그대로 두면 checkout이 실패한다)
            if (path / ".git" / "MERGE_HEAD").exists():
                self.abort_merge(path)
            # 끊긴 작업이 남긴 커밋 전 변경을 버린다 (서버 전용 사본이고, 그대로 두면 pull이 막힌다. 무시 파일(node_modules 등)은 남긴다)
            _run(["git", "reset", "--hard"], path)
            _run(["git", "clean", "-fd"], path)
            _run(["git", "fetch", "origin"], path, env=auth_env(token))
            base = self.default_branch(path)
            _run(["git", "checkout", base], path)
            _run(["git", "pull", "--ff-only", "origin", base], path, env=auth_env(token))
        elif path.exists():
            # .git 없이 디렉토리만 있으면 제거 후 재클론
            shutil.rmtree(path)
            self._clone(owner, name, token, path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._clone(owner, name, token, path)
        return path

    @staticmethod
    def _drop_dead_lock(lock: Path) -> None:
        """서버가 git 명령 도중 강제로 꺼지면 잠금이 남아 이 저장소의 모든 작업이 실패한다: 죽은 잠금만 지운다.
        서버가 켜지기 전에 생겼거나 git 명령의 제한 시간을 넘긴 잠금은 쥐고 있는 명령이 없다. 그 밖의 잠금은 도는 중일 수 있어 둔다"""
        try:
            made = lock.stat().st_mtime
        except FileNotFoundError:
            return
        if made < _STARTED or time.time() - made > 2 * GIT_TIMEOUT:
            lock.unlink(missing_ok=True)

    @staticmethod
    def default_branch(path: Path) -> str:
        """클론할 때 기록된 원격 기본 브랜치 이름 (origin/HEAD, 알 수 없으면 main)"""
        try:
            ref = _run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], path).strip()
            return ref.split("/", 1)[1] if "/" in ref else "main"
        except Exception:
            return "main"

    def _clone(self, owner: str, name: str, token: str, path: Path) -> None:
        """저장소 클론 (토큰은 주소가 아니라 환경변수로 넘긴다)"""
        _run(["git", "clone", f"https://github.com/{owner}/{name}.git", str(path)], path.parent, env=auth_env(token))

    @staticmethod
    def _clean_origin(path: Path) -> None:
        """옛 버전이 origin 주소에 남긴 토큰을 지운다"""
        url = subprocess.run(["git", "config", "remote.origin.url"], cwd=str(path), capture_output=True, text=True).stdout.strip()
        clean = re.sub(r"^(https?://)[^/@]+@", r"\1", url)
        if clean != url:
            _run(["git", "remote", "set-url", "origin", clean], path)

    def create_branch(self, repo_path: Path, branch: str) -> None:
        """새 브랜치 생성 (현재 HEAD 기준)"""
        if self._branch_exists(repo_path, branch):
            _run(["git", "checkout", branch], repo_path)
        else:
            _run(["git", "checkout", "-b", branch], repo_path)

    def checkout_remote_branch(self, repo_path: Path, branch: str) -> None:
        """원격에 올라간 브랜치를 받아 그 상태로 이동 (PR 수정 라운드용: 로컬 변경은 버린다)"""
        _run(["git", "fetch", "origin", branch], repo_path, env=auth_env())
        _run(["git", "checkout", "-B", branch, f"origin/{branch}"], repo_path)

    def merge_default(self, repo_path: Path) -> List[str]:
        """최신 기본 브랜치를 지금 브랜치에 합친다. 충돌한 파일 목록을 돌려준다(없으면 []).
        충돌하면 충돌 표시를 파일에 남겨 둔다: 개발자가 해결한 뒤 commit_changes가 병합 커밋으로 마무리한다"""
        default = self.default_branch(repo_path)
        _run(["git", "fetch", "origin", default], repo_path, env=auth_env())
        name, email = commit_author()
        merged = subprocess.run(
            ["git", "-c", f"user.name={name}", "-c", f"user.email={email}", "merge", "--no-edit", f"origin/{default}"],
            cwd=str(repo_path), capture_output=True, text=True, timeout=300,
        )
        if merged.returncode == 0:
            return []
        conflicts = [p for p in _run(["git", "diff", "--name-only", "--diff-filter=U"], repo_path).splitlines() if p]
        if not conflicts:
            # 충돌이 아닌 실패(원격 오류 등)는 그대로 알린다
            raise RuntimeError(redact(f"기본 브랜치 합치기 실패: {merged.stderr.strip()[:300]}"))
        return conflicts

    def abort_merge(self, repo_path: Path) -> None:
        """진행 중인 합치기를 취소하고 합치기 전 상태로 되돌린다"""
        _run(["git", "merge", "--abort"], repo_path)

    def _branch_exists(self, repo_path: Path, branch: str) -> bool:
        """브랜치 존재 여부 확인"""
        result = subprocess.run(
            ["git", "rev-parse", "--verify", branch],
            cwd=str(repo_path),
            capture_output=True,
            text=True,
        )
        return result.returncode == 0

    def delete_branch(self, repo_path: Path, branch: str) -> None:
        """브랜치 삭제 (로컬)"""
        _run(["git", "branch", "-D", branch], repo_path)

    def get_current_branch(self, repo_path: Path) -> str:
        """현재 브랜치 이름"""
        return _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], repo_path).strip()

    def push_branch(self, repo_path: Path, branch: str, token: str = "") -> None:
        """브랜치를 원격에 푸시 (토큰 없으면 실패)"""
        if not token:
            raise WorkspaceError("푸시하려면 GITHUB_TOKEN이 필요합니다")
        self._clean_origin(repo_path)
        _run(["git", "push", "origin", branch], repo_path, env=auth_env(token))

    def commit_changes(self, repo_path: Path, message: str) -> str:
        """모든 변경을 스테이징·커밋 (커밋 해시 반환)"""
        # package.json이 바뀌었으면 잠금 파일도 맞춰 함께 커밋한다
        refresh_lockfile(repo_path)
        _run(["git", "add", "-A"], repo_path)
        # 이 맥에는 전역 git 작성자 설정이 없어 커밋이 실패하므로 명령에 직접 지정한다
        # 기본값은 토큰 계정의 GitHub noreply 주소: 계정에 등록되지 않은 이메일이면 커밋이 계정에 연결되지 않는다
        name, email = commit_author()
        _run(["git", "-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-m", message], repo_path)
        return _run(["git", "rev-parse", "HEAD"], repo_path).strip()

    def cleanup(self, owner: str, name: str) -> None:
        """저장소 로컬 사본 제거"""
        path = self.root / owner / name
        if path.exists():
            shutil.rmtree(path)
