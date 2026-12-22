"""
처음 이슈를 등록한 저장소를 파일에 기억해, 대시보드가 .env의 GITHUB_REPOS에 적지 않아도 그 저장소의 이슈를 보여 주게 한다.
파일 위치는 KNOWN_REPOS_FILE 환경변수(기본: agent-server/known_repos.json).
"""

import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import List

_lock = threading.Lock()
_REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _path() -> Path:
    return Path(os.getenv("KNOWN_REPOS_FILE") or Path(__file__).parent / "known_repos.json")


def load_known_repos() -> List[str]:
    """기억해 둔 저장소 목록 (파일이 없거나 깨졌으면 빈 목록)"""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return [r for r in data if isinstance(r, str) and _REPO_PATTERN.match(r)]
    except (OSError, ValueError):
        return []


def remember_repo(repo: str) -> bool:
    """저장소를 기억한다. 새로 추가했으면 True. 형식(owner/repo)이 아니면 무시"""
    if not isinstance(repo, str) or not _REPO_PATTERN.match(repo):
        return False
    with _lock:
        repos = load_known_repos()
        if repo in repos:
            return False
        repos.append(repo)
        path = _path()
        # 쓰는 도중 서버가 꺼져도 파일이 깨지지 않도록 임시 파일에 쓴 뒤 바꿔치기한다
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".known_repos_")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(repos, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True


def forget_repo(repo: str) -> bool:
    """기억한 저장소를 지운다 (GitHub에서 지워진 저장소). 지웠으면 True"""
    with _lock:
        repos = load_known_repos()
        if repo not in repos:
            return False
        path = _path()
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".known_repos_")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump([r for r in repos if r != repo], f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
