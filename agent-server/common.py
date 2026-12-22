"""
서버 공용 설정과 도우미: 대상 저장소 목록, 에이전트 시작, 단계·중요도 상수, 로거
라우터는 `common.이름`으로 불러 쓴다 (테스트가 여기 값을 바꿔 끼우면 모든 라우터에 반영되도록)
"""

import json
import os
from pathlib import Path

from dotenv import load_dotenv

from logger import get_logger
from orchestrator import Stage, orchestrator
from repos import load_known_repos
from task_types import spawn

load_dotenv()


def _read_version() -> str:
    """프로젝트 버전: frontend/package.json의 version 하나만 올리면 서버 표기도 따라간다 (읽지 못하면 0.0.0)"""
    try:
        package = Path(__file__).resolve().parent.parent / "frontend" / "package.json"
        return json.loads(package.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return "0.0.0"


APP_VERSION = _read_version()

# 멀티 리포지토리 지원: GITHUB_REPOS (쉼표 구분) 또는 GITHUB_REPO (단일, 폴백)
def _parse_repos() -> list[str]:
    """저장소 목록 파싱: GITHUB_REPOS(쉼표 구분) 우선, 없으면 GITHUB_REPO"""
    repos_env = os.getenv("GITHUB_REPOS", "")
    if repos_env:
        # 쉼표로 구분된 저장소 목록 (공백 제거, 빈 문자열 제외)
        return [r.strip() for r in repos_env.split(",") if r.strip()]
    # 폴백: 단일 저장소 (하위 호환성)
    # 저장소를 정하지 않아도 된다: 이슈를 등록하거나 프로젝트를 만든 저장소는 자동으로 기억된다 (known_repos.json)
    return [r for r in [os.getenv("GITHUB_REPO", "").strip()] if r]


GITHUB_REPOS = _parse_repos()


# 단일 저장소 참조용 (기본값: 첫 번째 저장소)
GITHUB_REPO = GITHUB_REPOS[0] if GITHUB_REPOS else ""


# 로거
logger = get_logger("agent_server")


# 대시보드에 보여 주는 닫힌(종료) 이슈의 저장소별 최대 개수 (닫힌 이슈가 쌓여도 목록 조회가 느려지지 않도록)
CLOSED_ISSUE_LIMIT = 50


# 에이전트가 실제로 처리하는 단계 (그 외 단계는 라벨만 바꾸고 에이전트는 실행하지 않음)
AGENT_STAGES = {s.value for s in Stage}


# 중요도(화면 표기) 값과 GitHub 라벨 접두사 (라벨 이름 priority/* 는 기존 호환을 위해 유지)
VALID_PRIORITIES = ("높음", "보통", "낮음")


PRIORITY_PREFIX = "priority/"


def all_repos() -> list:
    """대시보드가 보여 줄 저장소: .env의 GITHUB_REPOS + 이슈를 등록하면서 기억된 저장소 (중복 제거)"""
    return list(dict.fromkeys([*GITHUB_REPOS, *load_known_repos()]))


def start_agent(stage: str, issue_number: int, repo: str):
    """에이전트 단계일 때만 오케스트레이터에 작업 등록 (없는 단계는 무시)"""
    if stage in AGENT_STAGES:
        # 참조를 남기고 실패를 로그로 남긴다 (그냥 create_task면 예외가 조용히 사라진다)
        spawn(orchestrator.process_stage(stage=stage, issue_number=issue_number, repo=repo))


async def read_json(request) -> dict:
    """요청 본문을 JSON 객체로 읽는다. 형식이 틀리면 500이 아니라 400으로 알린다"""
    from fastapi import HTTPException

    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="요청 본문이 올바른 JSON이 아닙니다") from None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="요청 본문은 JSON 객체여야 합니다")
    return body

