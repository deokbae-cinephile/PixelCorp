"""
자동 QA: 중요도 높음 이슈의 PR이 병합된 뒤 대표 대신 확인한다 (2026-12-15 대표 결정)

병합으로 생긴 병합 커밋의 CI를 끝까지 지켜본다 (병합 커밋을 모르면 기본 브랜치 최신 커밋, 취소됐으면 그 뒤 최신 커밋).
- 통과: 종료
- 실패: 기획부터 다시 하지 않고 개발자가 실패 내용으로 고쳐 새 PR을 올린다 (2026-12-22 대표 결정). 같은 이슈에서 한도를 넘으면 대표에게
- 시간 초과: 판단할 수 없어 대표에게
"""

import asyncio
import os
import time
from typing import Any, Awaitable, Callable, Optional, Tuple

from logger import get_logger

logger = get_logger("auto_qa")

# 자동 QA 결과 코멘트 머리말
PASSED_HEADER = "## ✅ 자동 QA를 통과했어요"
FAILED_NOTE = "자동 QA: 병합 뒤 기본 브랜치 CI가 실패했어요"
_OLD_FAILED_NOTE = "자동 QA: 병합 뒤 기본 브랜치 CI가 실패했습니다"
# 자동 QA 실패를 같은 이슈에서 다시 고치는 최대 횟수 (넘으면 대표가 본다)
MAX_REWORKS = 2


def _cfg():
    return {
        "poll": float(os.getenv("AUTO_QA_POLL_SECONDS", "30")),
        # 기본 브랜치에 CI가 안 도는 저장소(PR에서만 도는 경우)를 기다리는 시간
        "grace": float(os.getenv("AUTO_QA_GRACE_SECONDS", "120")),
        "timeout": float(os.getenv("AUTO_QA_TIMEOUT_SECONDS", "1200")),
    }


async def verify(github: Any, repo: str, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
                 sha: str = "") -> Tuple[Optional[bool], str]:
    """병합 커밋 sha의 CI로 확인한다 → (통과 True / 실패 False / 판단 불가 None, 설명)"""
    cfg = _cfg()
    # 확인 시점의 최신 커밋은 뒤이은 병합일 수 있다: 이 PR의 병합 커밋을 보고, 모를 때만(복구 순찰) 최신 커밋을 본다
    sha = sha or await asyncio.to_thread(github.branch_head_sha, repo)
    start = time.monotonic()
    while True:
        status = await asyncio.to_thread(github.get_ci_status, repo, sha)
        elapsed = time.monotonic() - start
        if status["ci"] == "success":
            return True, f"기본 브랜치 커밋 `{sha[:7]}`의 CI가 통과했어요."
        if status["ci"] == "failure":
            return False, "\n".join(status.get("failures") or ["CI 실패"])
        if status["ci"] == "cancelled":
            # 뒤이은 main 푸시가 이 커밋의 CI를 취소했다(cancel-in-progress): 그 최신 커밋의 CI로 다시 확인한다
            head = await asyncio.to_thread(github.branch_head_sha, repo)
            if head == sha:
                return None, f"기본 브랜치 커밋 `{sha[:7]}`의 CI가 취소돼 판단할 수 없어요."
            logger.info(f"자동 QA: `{sha[:7]}`의 CI가 취소돼 최신 커밋 `{head[:7]}`의 CI로 확인합니다")
            sha = head
            continue
        if status["ci"] == "none" and elapsed >= cfg["grace"]:
            # 기본 브랜치에서는 CI가 돌지 않는 저장소: 병합 전 PR의 CI 통과로 갈음한다
            return True, f"기본 브랜치에서는 CI가 돌지 않아, 병합 전 PR의 CI 통과로 확인을 갈음했어요 (`{sha[:7]}`)."
        if elapsed >= cfg["timeout"]:
            return None, f"기본 브랜치 CI가 {int(cfg['timeout'] // 60)}분 안에 끝나지 않았어요 (`{sha[:7]}`)."
        await sleep(cfg["poll"])


def rework_count(comments: list) -> int:
    """이 이슈가 자동 QA 실패로 다시 고친 횟수 (대기로 돌려보내던 때의 코멘트도 센다)"""
    # 해요체로 바꾸기 전 문구로 남은 코멘트도 센다
    return sum(1 for c in comments if any(n in (c.get("body") or "") for n in (FAILED_NOTE, _OLD_FAILED_NOTE)))
