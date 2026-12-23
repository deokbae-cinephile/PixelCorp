"""
PixelCorp 변경 정책
에이전트가 코드를 수정할 때의 상한과 보호 경로를 강제한다.
"""

import fnmatch
import re
from typing import List, Tuple
from pathlib import Path


# 수정 금지 경로 (글로브 패턴) — 에이전트가 건드릴 수 없는 핵심 설정
PROTECTED_PATHS: List[str] = [
    ".git/*",
    ".env",
    ".env.*",
    # 하위 폴더의 비밀값 파일도 막는다 (모노레포의 apps/web/.env 등)
    "**/.env",
    "**/.env.*",
    "secrets/**",
    "**/secrets/**",
    "credentials/**",
    # fnmatch의 *는 /도 포함해 맨 위와 하위 폴더를 모두 막는다
    "*.pem",
    "*.key",
    ".github/workflows/shell.yml",
    # 서버 실행·노출 설정 (127.0.0.1 바인딩, tailnet 전용)은 에이전트가 바꾸지 못하게 한다
    "scripts/start-servers.sh",
    "scripts/Caddyfile",
    "agent-server/venv/**",
    "workspaces/**",
    # 서버가 잠금 파일을 맞출 때 패키지 매니저가 읽어 실행할 수 있는 설정 (모델이 서버에서 코드를 돌리지 못하게)
    ".pnpmfile.*",
    "**/.pnpmfile.*",
    ".npmrc",
    "**/.npmrc",
    ".yarnrc",
    ".yarnrc.yml",
    "**/.yarnrc",
    "**/.yarnrc.yml",
    # .yarnrc의 yarn-path가 가리킬 수 있는 저장소 안 yarn 실행 파일·플러그인
    ".yarn/releases/**",
    ".yarn/plugins/**",
    "**/.yarn/releases/**",
    "**/.yarn/plugins/**",
]

# 한 번에 수정할 수 있는 최대 파일 수 (변경 상한)
MAX_CHANGED_FILES = 50

# 보호 패턴에 걸려도 허용하는 예시 파일 (비밀값 없이 변수 이름만 적는 틀이라 새 프로젝트 구성에 필요하다)
ALLOWED_PATHS: List[str] = [".env.example", "**/.env.example", ".env.sample", "**/.env.sample"]


def is_outside_repo(file_path: str) -> bool:
    """저장소 밖을 가리키는 경로인지 (절대 경로, 상위 폴더 이동 '..', 윈도 드라이브·역슬래시)

    모델이 준 경로를 그대로 작업 폴더에 붙이면 '/etc/x'는 그 절대 경로로, '../x'는 폴더 밖으로 쓰인다.
    """
    if not file_path or file_path.startswith(("/", "~")) or "\\" in file_path or re.match(r"^[A-Za-z]:", file_path):
        return True
    return ".." in Path(file_path).parts


def is_protected_path(file_path: str) -> bool:
    """보호된 경로인지 확인 (글로브 패턴 매칭, 예시 파일은 제외)"""
    if any(fnmatch.fnmatch(file_path, pattern) for pattern in ALLOWED_PATHS):
        return False
    return any(fnmatch.fnmatch(file_path, pattern) for pattern in PROTECTED_PATHS)


def validate_changes(files: List[dict]) -> Tuple[bool, str]:
    """전체 변경사항에 대한 정책 검증 실행

    Args:
        files: [{path, content}, ...] 형태

    Returns:
        (통과 여부, 실패 시 사유)
    """
    if not files:
        return True, ""

    # 한 번에 너무 많은 파일을 바꾸는 응답은 모델이 저장소를 통째로 다시 쓰려는 경우가 많아 막는다
    if len(files) > MAX_CHANGED_FILES:
        return False, f"변경 파일이 {len(files)}개로 상한({MAX_CHANGED_FILES}개)을 넘었습니다"

    for f in files:
        path = f.get("path", "")
        if is_outside_repo(path):
            return False, f"저장소 밖을 가리키는 경로 '{path}'"
        if is_protected_path(path):
            return False, f"보호된 경로 '{path}' 수정 시도"

    return True, ""
