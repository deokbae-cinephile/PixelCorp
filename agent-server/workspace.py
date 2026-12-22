"""
PixelCorp 작업 공간 관리
에이전트가 코드를 수정할 로컬 저장소 사본을 준비·정리한다.
"""

import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional, List

from logger import get_logger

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


def _run(cmd: list, cwd: Path, env: Optional[dict] = None) -> str:
    """서브프로세스 실행 (실패 시 stderr를 포함한 오류 발생). env를 주면 현재 환경에 덧붙인다"""
    result = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=300,
        env={**os.environ, **env} if env else None,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:500]
        raise WorkspaceError(f"명령 실패: {' '.join(cmd)}\n{detail}")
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

    def repo_path(self, owner: str, name: str) -> Path:
        """저장소 로컬 경로 반환 (클론이 없으면 생성)"""
        path = self.root / owner / name
        if not path.exists():
            raise WorkspaceError(f"저장소가 로컬에 없습니다: {owner}/{name}")
        return path

    def ensure_repo(self, owner: str, name: str, token: str = "") -> Path:
        """저장소 클론 또는 최신화 (원격의 기본 브랜치 기준: main이 아닐 수도 있다)"""
        path = self.root / owner / name
        if path.exists() and (path / ".git").exists():
            # 충돌 해결이 도중에 실패해 병합 중으로 남았으면 먼저 취소한다 (그대로 두면 checkout이 실패한다)
            if (path / ".git" / "MERGE_HEAD").exists():
                self.abort_merge(path)
            # 끊긴 작업이 남긴 커밋 전 변경을 버린다 (서버 전용 사본이고, 그대로 두면 pull이 막힌다. 무시 파일(node_modules 등)은 남긴다)
            _run(["git", "reset", "--hard"], path)
            _run(["git", "clean", "-fd"], path)
            _run(["git", "fetch", "origin"], path)
            base = self.default_branch(path)
            _run(["git", "checkout", base], path)
            _run(["git", "pull", "--ff-only", "origin", base], path)
        elif path.exists():
            # .git 없이 디렉토리만 있으면 제거 후 재클론
            shutil.rmtree(path)
            self._clone(owner, name, token, path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._clone(owner, name, token, path)
        return path

    @staticmethod
    def default_branch(path: Path) -> str:
        """클론할 때 기록된 원격 기본 브랜치 이름 (origin/HEAD, 알 수 없으면 main)"""
        try:
            ref = _run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], path).strip()
            return ref.split("/", 1)[1] if "/" in ref else "main"
        except Exception:
            return "main"

    def _clone(self, owner: str, name: str, token: str, path: Path) -> None:
        """저장소 클론 (토큰이 있으면 인증된 원격 사용)"""
        url = f"https://github.com/{owner}/{name}.git"
        if token:
            # 토큰을 URL에 포함해 인증 (git 실행 명령에는 노출되지 않음)
            url = f"https://x-access-token:{token}@github.com/{owner}/{name}.git"
        _run(["git", "clone", url, str(path)], path.parent)

    def create_branch(self, repo_path: Path, branch: str) -> None:
        """새 브랜치 생성 (현재 HEAD 기준)"""
        if self._branch_exists(repo_path, branch):
            _run(["git", "checkout", branch], repo_path)
        else:
            _run(["git", "checkout", "-b", branch], repo_path)

    def checkout_remote_branch(self, repo_path: Path, branch: str) -> None:
        """원격에 올라간 브랜치를 받아 그 상태로 이동 (PR 수정 라운드용: 로컬 변경은 버린다)"""
        _run(["git", "fetch", "origin", branch], repo_path)
        _run(["git", "checkout", "-B", branch, f"origin/{branch}"], repo_path)

    def merge_default(self, repo_path: Path) -> List[str]:
        """최신 기본 브랜치를 지금 브랜치에 합친다. 충돌한 파일 목록을 돌려준다(없으면 []).
        충돌하면 충돌 표시를 파일에 남겨 둔다: 개발자가 해결한 뒤 commit_changes가 병합 커밋으로 마무리한다"""
        default = self.default_branch(repo_path)
        _run(["git", "fetch", "origin", default], repo_path)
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
            raise RuntimeError(f"기본 브랜치 합치기 실패: {merged.stderr.strip()[:300]}")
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
        url = f"https://x-access-token:{token}@github.com/{repo_path.parent.name}/{repo_path.name}.git"
        # 원격 URL에 토큰을 임시 설정
        _run(["git", "remote", "set-url", "origin", url], repo_path)
        try:
            _run(["git", "push", "origin", branch], repo_path)
        finally:
            # 토큰이 포함된 원격 URL을 원래 형태로 복원
            clean_url = f"https://github.com/{repo_path.parent.name}/{repo_path.name}.git"
            _run(["git", "remote", "set-url", "origin", clean_url], repo_path)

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

    def get_repo_size_mb(self, owner: str, name: str) -> int:
        """저장소의 로컬 크기 (MB) 반환"""
        path = self.root / owner / name
        if not path.exists():
            return 0

        total_size = 0
        for dirpath, _dirnames, filenames in os.walk(path):
            for filename in filenames:
                filepath = Path(dirpath) / filename
                total_size += filepath.stat().st_size

        return round(total_size / (1024 * 1024), 1)

    def list_repos(self) -> List[dict]:
        """로컬에 있는 모든 저장소 목록"""
        repos = []

        if not self.root.exists():
            return repos

        for owner_dir in self.root.iterdir():
            if not owner_dir.is_dir():
                continue

            for repo_dir in owner_dir.iterdir():
                if not repo_dir.is_dir() or not (repo_dir / ".git").exists():
                    continue

                repos.append({
                    'owner': owner_dir.name,
                    'name': repo_dir.name,
                    'path': str(repo_dir),
                    'size_mb': self.get_repo_size_mb(owner_dir.name, repo_dir.name)
                })

        return repos

    def acquire_lock(self, owner: str, name: str) -> bool:
        """워크스페이스 잠금 파일 생성 (동시 실행 방지)"""
        path = self.root / owner / name
        if not path.exists():
            return False
        
        lock_file = path / ".lock"
        if lock_file.exists():
            # 이미 잠겨 있음
            return False
        
        # 잠금 파일 생성
        lock_file.write_text(str(os.getpid()))
        return True
    
    def release_lock(self, owner: str, name: str) -> None:
        """워크스페이스 잠금 파일 제거"""
        path = self.root / owner / name
        if not path.exists():
            return
        
        lock_file = path / ".lock"
        if lock_file.exists():
            lock_file.unlink()
    
    def get_total_workspace_size_mb(self) -> float:
        """전체 워크스페이스 크기 (MB)"""
        if not self.root.exists():
            return 0.0
        
        total_size = 0
        for dirpath, _dirnames, filenames in os.walk(self.root):
            for filename in filenames:
                filepath = Path(dirpath) / filename
                total_size += filepath.stat().st_size
        
        return round(total_size / (1024 * 1024), 1)
    
    def cleanup_old_workspaces(self, max_size_mb: float = 500.0) -> List[str]:
        """오래된 워크스페이스 자동 정리 (500MB 초과 시)"""
        cleaned = []
        
        if not self.root.exists():
            return cleaned
        
        current_size = self.get_total_workspace_size_mb()
        
        # 500MB를 초과하면 오래된 워크스페이스 정리
        if current_size <= max_size_mb:
            return cleaned
        
        # 저장소별 크기와 마지막 수정 시간 수집
        repos = []
        for owner_dir in self.root.iterdir():
            if not owner_dir.is_dir():
                continue
            
            for repo_dir in owner_dir.iterdir():
                if not repo_dir.is_dir() or not (repo_dir / ".git").exists():
                    continue
                
                repo_path = owner_dir.name / repo_dir.name
                size_mb = self.get_repo_size_mb(owner_dir.name, repo_dir.name)
                mtime = (repo_dir / ".git" / "HEAD").stat().st_mtime if (repo_dir / ".git" / "HEAD").exists() else 0
                
                repos.append({
                    'owner': owner_dir.name,
                    'name': repo_dir.name,
                    'path': repo_path,
                    'size_mb': size_mb,
                    'mtime': mtime
                })
        
        #_mtime 기준 정렬 (오래된 것 먼저)
        repos.sort(key=lambda x: x['mtime'])
        
        # 전체 크기가 max_size_mb를 아래로 있을 때까지 오래된 것 제거
        while current_size > max_size_mb and repos:
            to_cleanup = repos.pop(0)
            
            # 잠금 파일 확인 (사용 중이면 건너뛰기)
            lock_file = to_cleanup['path'] / '.lock'
            if lock_file.exists():
                continue
            
            shutil.rmtree(to_cleanup['path'])
            current_size -= to_cleanup['size_mb']
            cleaned.append(f"{to_cleanup['owner']}/{to_cleanup['name']}")
        
        return cleaned
    
    def list_orphan_branches(self, owner: str, name: str) -> List[str]:
        """고아 브랜치 감지 (origin/main에 없는 로컬 브랜치)"""
        path = self.root / owner / name
        if not path.exists() or not (path / ".git").exists():
            return []
        
        try:
            # 로컬 브랜치 목록
            result = _run(["git", "branch"], path)
            branches = [b.strip().lstrip('*').split()[0] for b in result.split('\n') if b.strip()]
            
            # main 브랜치는 제외
            branches = [b for b in branches if b not in ['main', 'master']]
            
            return branches
        except Exception:
            return []
    
# 전역 인스턴스 (재정의)
manager = WorkspaceManager()
