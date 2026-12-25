"""
PixelCorp Delivery (QA 단계의 PR 감시)

개발자가 PR을 올린 뒤 이 모듈이 이어받는다.
1. `@coderabbitai review`로 리뷰를 요청하고, CI 결과와 CodeRabbit 리뷰가 나올 때까지 기다린다(리뷰는 반드시 받는다).
2. CI 실패나 CodeRabbit 인라인 지적이 있으면 개발 모델이 고쳐 같은 브랜치에 다시 푸시한다(최대 N회).
3. CI가 통과하고 리뷰를 받았고 새 지적이 없으면 PR을 squash로 병합한다(= 배포). 리뷰가 끝내 오지 않으면 병합하지 않고 멈춘다.
GitHub 호출은 동기 라이브러리라 스레드로 실행하고, 시간 관련 설정은 환경변수로 바꿀 수 있다.
"""

import asyncio
import re
import os
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Union
from git_client.client import RateLimited
from logger import get_logger

# print 대신 구조화 로거로 남겨 logs/backend.log에서 찾을 수 있게 한다
logger = get_logger("delivery")


def _cfg() -> Dict[str, float]:
    """환경변수에서 읽는 시간·횟수 설정 (호출할 때마다 읽어 테스트에서 바꾸기 쉽게 한다)"""
    return {
        "poll": float(os.getenv("DELIVERY_POLL_SECONDS", "30")),
        # CI가 끝나기를 기다리는 최대 시간
        "ci_timeout": float(os.getenv("DELIVERY_CI_TIMEOUT_SECONDS", "1200")),
        # PR을 올린 직후에는 검사가 아직 등록되지 않았을 수 있어, 검사가 하나도 안 보여도 이만큼은 기다린다
        "ci_grace": float(os.getenv("DELIVERY_CI_GRACE_SECONDS", "90")),
        # 리뷰를 요청한 뒤 기다리는 최대 시간. 지나도 리뷰가 없으면 병합하지 않고 멈춘다
        # (리뷰는 반드시 받는다. 2026-12-18 대표 결정. 그 전에는 3분만 기다리고 병합했다)
        "review_timeout": float(os.getenv("DELIVERY_REVIEW_TIMEOUT_SECONDS", "900")),
        # CodeRabbit 검사가 아직 도는 중이면 위 제한을 넘겨도 이때까지는 기다린다 (리뷰 중에 멈췄다)
        "review_progress_timeout": float(os.getenv("DELIVERY_REVIEW_PROGRESS_TIMEOUT_SECONDS", "3600")),
        "max_fix_rounds": int(os.getenv("DELIVERY_MAX_FIX_ROUNDS", "3")),
    }


# CI가 하나도 없는 저장소: 병합하지 않고 개발 에이전트에게 CI 워크플로를 먼저 추가시킨다.
# 개발 에이전트는 이 표시로 "CI 구축 요청"임을 알아보고 저장소 구조를 프롬프트에 넣는다
NO_CI_MARKER = "[CI 없음]"
NO_CI_REQUEST = (
    f"{NO_CI_MARKER} 이 저장소에는 PR에서 실행되는 CI(GitHub Actions)가 없어요. "
    "`.github/workflows/ci.yml`을 추가하세요(이미 워크플로가 있는데 pull_request에서 실행되지 않으면 그 파일을 고치세요). "
    "pull_request와 main 브랜치 push에서 실행되고, AGENTS.md에 적힌 설치·테스트·빌드 명령을 쓰세요. "
    "명령이 적혀 있지 않으면 아래 프로젝트 파일(package.json, pyproject.toml, requirements.txt 등)을 보고 "
    "가장 기본적인 검사(의존성 설치, 린트·테스트가 있으면 테스트, 빌드)만 넣으세요. 존재하지 않는 명령을 만들어 쓰지 마세요."
)


# 리뷰 요청 코멘트: 별 10개 미만 공개 저장소는 CodeRabbit이 자동으로 리뷰하지 않아 직접 부른다 (PR당 한 번, v3.3.0)
REVIEW_REQUEST = "@coderabbitai review"

# 다시 돌려도 결과가 같은 실패(서식·린트·타입·잠금 파일)를 확정하는 진단 문구. 이런 실패는 재실행하지 않고 바로 고친다.
# 명령 문자열(prettier --check, --frozen-lockfile 등)은 성공한 단계에도 찍히므로 넣지 않는다 (네트워크 오류를 고정 실패로 볼 수 있다)
_DETERMINISTIC = re.compile(
    r"Code style issues found|error TS\d+|✖ \d+ problems? \(|ERR_PNPM_OUTDATED_LOCKFILE|"
    r"npm ci can only install packages when|Lockfile is not up to date", re.I)


def deterministic_failure(failures: List[str]) -> bool:
    """CI 실패가 모두 다시 돌려도 같은 종류인지 (불안정한 테스트로 볼 여지가 없으면 재실행으로 시간을 쓰지 않는다)"""
    return bool(failures) and all(_DETERMINISTIC.search(f) for f in failures)
# 리뷰 한도로 기다렸다 다시 요청하는 최대 횟수 (커밋 하나에, 그 뒤에도 없으면 제한 시간 뒤 멈춘다)
MAX_REVIEW_LIMIT_WAITS = 3


# CodeRabbit 인라인 지적의 심각도 (아이콘 뒤 첫 단어: Critical·Major·Minor·Trivial 등)
_SEVERITY = re.compile(r"</picture>\s*(Critical|Major|Minor|Trivial|Nitpick|Info)\b", re.I)
# 고치는 심각도 (그 밖은 PR에 남겨 둔다)
FIX_SEVERITIES = {"critical", "major"}


def important_feedback(feedback: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """고칠 지적만: Critical·Major, 그리고 심각도 표시가 없는 지적 (모르면 중요하다고 본다)"""
    kept = []
    for f in feedback:
        m = _SEVERITY.search(f.get("body") or "")
        if not m or m.group(1).lower() in FIX_SEVERITIES:
            kept.append(f)
    return kept


# 충돌 때문에 기본 브랜치를 합쳐 넣는 최대 횟수 (감시 한 번에)
MAX_BRANCH_UPDATES = 2
# 기다리는 중이나 병합 직전에 드러난 충돌을 다시 살피는 최대 횟수 (GitHub 값이 오락가락해도 끝없이 돌지 않게)
MAX_LATE_CONFLICTS = 5
# GitHub 일시 오류 뒤 다시 시도하기 전에 기다리는 시간(초)들. 다 쓰면 멈춘다
RETRY_WAITS = (5, 15, 30, 60, 120)
# 수정 함수가 "리뷰 지적을 봤지만 고칠 것이 없다"고 돌려주는 값 (실패가 아니다)
NOCHANGE = "nochange"

# GitHub가 자동으로 합치지 못하는 충돌: 개발 에이전트가 PR 브랜치에 기본 브랜치를 합쳐 충돌을 직접 해결한다.
# 개발 에이전트는 이 표시로 "충돌 해결 요청"임을 알아본다
CONFLICT_MARKER = "[충돌]"
CONFLICT_REQUEST = (
    f"{CONFLICT_MARKER} 이 PR이 기본 브랜치와 충돌해 CI가 돌지 않아요. 기본 브랜치를 합쳐 둔 상태이니, "
    "충돌 표시가 남은 파일에서 양쪽 변경을 모두 살려 합치고 검사를 통과시키세요."
)


class StateUnknown(RuntimeError):
    """이슈가 아직 감시 대상인지 끝내 읽지 못했다: 멈춤으로 표시하지 않고 복구 순찰에 맡긴다"""


@dataclass
class DeliveryResult:
    merged: bool
    message: str
    fix_rounds: int = 0
    aborted: bool = False  # 사용자가 카드를 다른 단계로 옮겨 감시를 멈춘 경우 (실패로 알리지 않는다)
    merge_sha: str = ""    # 병합 커밋
    external: bool = False  # 서버가 아니라 사람이 먼저 병합한 경우


# 이슈가 PR 감시를 벗어났을 때(대표가 다른 칸·종료로 옮김) 남기는 사유
LEFT_MESSAGE = "이슈가 PR 감시(QA 칸)를 벗어나 감시를 멈췄어요"


# 수정 함수: (저장소, 브랜치, 이슈 번호, CI 실패 목록, 리뷰 지적 목록) → 푸시까지 성공했는지 (또는 NOCHANGE)
Fixer = Callable[[str, str, int, List[str], List[Dict[str, Any]]], Awaitable[Union[bool, str]]]


class DeliveryPipeline:
    """PR 하나를 CI 통과·리뷰 반영·병합까지 이끄는 감시자"""

    def __init__(
        self,
        github,
        fixer: Fixer,
        progress: Optional[Callable[[str], Awaitable[None]]] = None,
        is_active: Optional[Callable[[], Awaitable[bool]]] = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        use_review: bool = True,
        design_check: Optional[Callable[[], Awaitable[Optional[tuple]]]] = None,
    ):
        self.github = github
        # False면 CodeRabbit 리뷰를 요청하지도 기다리지도 않는다 (서버가 정해진 방식으로 만드는 초기 세팅 PR과 봇 PR: CI만 본다)
        self.use_review = use_review
        # 리뷰를 요청한 커밋 → (요청 시각 _clock, 요청 시각 ISO). 한 커밋에 한 번만 요청한다
        self._review_requested: Dict[str, tuple] = {}
        # 이미 리뷰를 받은 PR의 수정 커밋: 리뷰 없이 CI만 본다
        self._review_waived: set = set()
        # 리뷰 한도로 다시 요청할 시각(monotonic)과 한도로 기다린 횟수 (커밋별)
        self._review_retry: Dict[str, float] = {}
        self._review_limit_waits: Dict[str, int] = {}
        # 실패한 CI를 한 번 다시 돌린 커밋 (불안정한 테스트를 수정 횟수로 세기 전에 거른다, 커밋마다 한 번)
        self._ci_rerun: Set[str] = set()
        self.fixer = fixer
        # 화면 작업이면 병합 직전에 레퍼런스와 기계로 비교한다: (점수, 차이 목록) 또는 찍지 못하면 None
        self._design_check = design_check
        self._progress = progress
        self._is_active = is_active
        self._sleep = sleep
        # 오류·요청 한도로 쉰 시간(초)
        self._paused = 0.0

    def _clock(self) -> float:
        """기다린 시간을 재는 시계 (오류·요청 한도로 쉰 시간은 CI·리뷰 제한 시간에 넣지 않는다)"""
        return time.monotonic() - self._paused

    async def _call(self, fn, *args):
        """GitHub 호출 (동기 함수를 스레드에서 부른다)"""
        return await self._retry(lambda: asyncio.to_thread(fn, *args))

    async def _retry(self, start_call):
        """일시 오류는 간격을 늘리며 다시 시도하고, 요청 한도에 걸리면 풀릴 때까지 기다린다.
        오류 한 번에 감시를 끝내면 이슈가 멈춤으로 남아 대표가 손으로 이어야 했다"""
        for pause in (*RETRY_WAITS, None):
            try:
                return await start_call()
            except Exception as e:
                if pause is None:
                    raise
                if isinstance(e, RateLimited):
                    pause = e.wait + 5
                logger.warning(f"PR 감시: GitHub 호출 실패, {int(pause)}초 뒤 다시 시도합니다: {e}")
            start = time.monotonic()
            await self._sleep(pause)
            self._paused += time.monotonic() - start

    async def _pr_info(self, repo: str, pr_number: int) -> Dict[str, Any]:
        """PR 상태. GitHub가 충돌 여부를 계산하는 중(mergeable이 None)이면 잠깐씩 기다려 다시 읽는다"""
        poll = _cfg()["poll"]
        for _ in range(6):
            info = await self._call(self.github.get_pr_info, repo, pr_number)
            if info.get("mergeable") is not None or info.get("merged") or info.get("state") == "closed":
                break
            await self._sleep(poll / 4)
        return info

    async def _say(self, message: str):
        """진행 상황을 알린다 (알림 실패가 감시를 멈추지 않도록 예외는 삼킨다)"""
        if self._progress:
            try:
                await self._progress(message)
            except Exception as e:
                logger.warning(f"배포 진행 알림 실패 (무시): {e}")

    async def _left(self) -> bool:
        """이슈가 PR 감시를 벗어났는지 (CI를 기다리는 사이 대표가 종료할 수 있어 고치기·병합 직전에 다시 본다)"""
        if not self._is_active:
            return False
        # 확인하지 못한 채 고치거나 병합하지 않는다: 일시 오류는 다시 읽고, 끝내 모르면 예외로 감시를 끝낸다 (복구 순찰이 다시 붙인다)
        try:
            return not await self._retry(self._is_active)
        except Exception as e:
            raise StateUnknown(f"이슈 상태를 읽지 못했습니다: {e}") from e

    async def run(self, repo: str, issue_number: int, pr_number: int, branch: str, start_round: int = 0) -> DeliveryResult:
        """start_round: 이어 갈 때 앞서 고친 횟수 (서버를 다시 켜도 한도를 다시 세지 않게)"""
        cfg = _cfg()
        seen: Set[int] = set()  # 이미 반영한 CodeRabbit 코멘트 (같은 지적을 다시 고치지 않도록)
        ci_requested = False    # CI 구축을 한 번 요청했는지
        branch_updates = 0      # 충돌 때문에 기본 브랜치를 합쳐 넣은 횟수
        conflict_fixed = False  # 개발자에게 충돌 해결을 한 번 맡겼는지
        late_conflicts = 0      # 기다리는 중이나 병합 직전에 충돌이 드러난 횟수
        design_fixes = 0        # 디자인 QA 차이를 고친 횟수 (CI 수정 횟수와 따로 센다)

        # 수정 횟수는 CI 실패·리뷰 지적을 고친 것만 센다. CI 다시 돌리기, 충돌 해결, CI 추가, 디자인 수정은 저마다 한도가 따로 있다
        round_no = min(start_round, cfg["max_fix_rounds"])
        while True:
            # 사용자가 카드를 다른 단계로 옮겼다면 더 진행하지 않는다
            if await self._left():
                return DeliveryResult(False, LEFT_MESSAGE, round_no, aborted=True)

            # 기본 브랜치와 충돌하면 GitHub가 PR의 CI를 아예 돌리지 않는다: 먼저 기본 브랜치를 합쳐 넣는다
            info = await self._pr_info(repo, pr_number)
            if info.get("mergeable") is False and not info.get("merged"):
                if branch_updates < MAX_BRANCH_UPDATES and await self._call(self.github.update_pr_branch, repo, pr_number):
                    branch_updates += 1
                    await self._say("기본 브랜치와 충돌해 CI가 돌지 않아, 기본 브랜치를 PR에 합쳐 넣었어요. CI를 다시 기다리고 있어요.")
                else:
                    # 같은 줄을 양쪽에서 고쳐 자동으로 못 합치면, 한 번은 개발자가 기본 브랜치를 합쳐 직접 해결한다
                    if conflict_fixed:
                        return DeliveryResult(False, "기본 브랜치와 충돌해 CI가 돌지 않고, 개발자가 합쳐 봐도 충돌이 남아 멈췄어요", round_no)
                    conflict_fixed = True
                    await self._say("기본 브랜치와 같은 곳을 고쳐 자동으로 합칠 수 없어, 개발자가 기본 브랜치를 합쳐 충돌을 해결하고 있어요.")
                    if await self._left():
                        return DeliveryResult(False, LEFT_MESSAGE, round_no, aborted=True)
                    if not await self.fixer(repo, branch, issue_number, [CONFLICT_REQUEST], []):
                        return DeliveryResult(False, "기본 브랜치와의 충돌을 해결하거나 푸시하지 못했어요", round_no)
                    continue

            checks = await self._wait_for_checks(repo, pr_number)
            if checks.get("merged"):
                return DeliveryResult(True, "PR이 이미 병합되어 있어요", round_no, merge_sha=checks.get("merge_sha", ""), external=True)
            if checks.get("conflict"):
                # 기다리는 사이 다른 PR이 병합돼 충돌했다: 맨 위로 돌아가 충돌부터 푼다
                late_conflicts += 1
                if late_conflicts > MAX_LATE_CONFLICTS:
                    return DeliveryResult(False, "기본 브랜치와의 충돌이 되풀이돼 멈췄어요", round_no)
                continue
            if checks.get("closed"):
                return DeliveryResult(False, "PR이 병합되지 않고 닫혔어요", round_no)
            if checks["timed_out"]:
                return DeliveryResult(False, "CI가 제한 시간 안에 끝나지 않았어요", round_no)

            # CI가 하나도 없으면 병합하지 않는다. 한 번은 개발 에이전트에게 CI를 만들게 하고, 그래도 없으면 멈춘다
            if checks["ci"] == "none":
                # 워크플로가 이미 있는데 검사가 없으면 CI를 새로 만들 일이 아니다 (트리거 조건·충돌 등): 손대지 않고 멈춘다
                if not ci_requested and await self._call(self.github.has_workflows, repo):
                    return DeliveryResult(
                        False,
                        "저장소에 CI 워크플로가 있는데 이 커밋에서는 CI가 돌지 않았어요. 워크플로의 실행 조건(브랜치·경로)이나 GitHub Actions 설정을 확인해 주세요",
                        round_no,
                    )
                if ci_requested:
                    return DeliveryResult(False, "CI 워크플로를 추가했지만 검사가 나타나지 않아 병합하지 않고 멈췄어요", round_no)
                ci_requested = True
                if await self._left():
                    return DeliveryResult(False, LEFT_MESSAGE, round_no, aborted=True)
                await self._say("이 저장소에는 CI(자동 검사)가 없어 병합하지 않고, 먼저 CI 워크플로를 추가하고 있어요.")
                if not await self.fixer(repo, branch, issue_number, [NO_CI_REQUEST], []):
                    return DeliveryResult(False, "CI 워크플로를 만들거나 푸시하지 못했어요", round_no)
                continue

            if self.use_review:
                all_feedback = await self._call(self.github.get_review_feedback, repo, pr_number, "coderabbitai", seen)
                # Critical·Major만 고친다. Minor 이하(표현·취향)는 PR에 남겨 두고 고치느라 시간을 쓰지 않는다
                feedback = important_feedback(all_feedback)
                # 고칠 지적은 수정에 넘긴 뒤에 본 것으로 센다 (먼저 세면 CI를 다시 돌리는 사이 고치지 않은 채 사라진다)
                seen.update(f["id"] for f in all_feedback if f not in feedback)
                if len(feedback) < len(all_feedback):
                    await self._say(f"CodeRabbit 지적 {len(all_feedback)}건 중 사소한 {len(all_feedback) - len(feedback)}건은 고치지 않고 PR에 남겨 둘게요.")
            else:
                feedback = []
            failures = checks["failures"] if checks["ci"] == "failure" else []

            # CI 실패는 고치기 전에 한 번 다시 돌려 본다: 불안정한 테스트면 코드를 고치지 않고 통과한다 (수정 횟수에 넣지 않음)
            sha = info.get("head_sha", "")
            if failures and sha and sha not in self._ci_rerun and not deterministic_failure(failures):
                self._ci_rerun.add(sha)
                if await self._call(self.github.rerun_failed_ci, repo, sha):
                    await self._say(f"CI 실패 {len(failures)}건: 불안정한 테스트일 수 있어 실패한 검사를 한 번 다시 돌리고 있어요.")
                    # 다시 돌린 검사가 등록되기 전에 옛 실패를 다시 읽지 않게 잠깐 기다린다
                    await self._sleep(cfg["ci_grace"])
                    continue

            # 리뷰는 반드시 받는다: 고칠 것이 없는데 리뷰가 끝내 오지 않았으면 병합하지 않고 멈춘다 (CI 실패가 있으면 그것부터 고친다)
            if checks.get("review_missing") and not failures and not feedback:
                minutes = int(cfg["review_timeout"] // 60)
                return DeliveryResult(
                    False,
                    f"CodeRabbit 리뷰를 요청했지만 {minutes}분 안에 오지 않아 병합하지 않았어요. "
                    "CodeRabbit 설치 상태를 확인한 뒤 상세보기의 **다시 진행** 버튼을 눌러 주세요",
                    round_no,
                )

            # CI는 통과했고 리뷰 지적만 남았다: 지적은 고칠 때마다 새로 나올 수 있어 한도 뒤에는 병합한다 (CI가 안전장치)
            leftover = len(feedback) if round_no >= cfg["max_fix_rounds"] else 0
            if not failures and (not feedback or leftover):
                # 디자인 QA: 레퍼런스와 같은 크기로 찍어 비교하고, 미달이면 차이를 고친 뒤 다시 본다 (2026-12-19 대표 결정)
                if self._design_check:
                    import design_ref
                    verdict = await self._design_check()
                    if verdict and verdict[0] < design_ref.PASS_SCORE:
                        score, diffs = verdict
                        if design_fixes >= design_ref.MAX_DESIGN_FIXES:
                            return DeliveryResult(
                                False,
                                f"디자인 QA {score}점(기준 {design_ref.PASS_SCORE}점)이 {design_fixes}번 고친 뒤에도 미달이라 멈췄어요. "
                                "남은 차이: " + " / ".join(diffs[:5]),
                                round_no,
                            )
                        if await self._left():
                            return DeliveryResult(False, LEFT_MESSAGE, round_no, aborted=True)
                        design_fixes += 1
                        await self._say(f"디자인 QA {score}점(기준 {design_ref.PASS_SCORE}점): 레퍼런스와 다른 점 {len(diffs)}가지를 고치고 있어요(디자인 수정 {design_fixes}회차).")
                        if not await self.fixer(repo, branch, issue_number, [f"{design_ref.DESIGN_MARKER} {d}" for d in diffs], []):
                            return DeliveryResult(False, "디자인 QA 차이를 고치거나 푸시하지 못했어요", round_no)
                        continue
                result = await self._merge(repo, pr_number, round_no, checks.get("head_sha", ""))
                if result is None:
                    late_conflicts += 1
                    if late_conflicts > MAX_LATE_CONFLICTS:
                        return DeliveryResult(False, "병합하려 할 때마다 충돌하거나 새 커밋이 올라와 멈췄어요", round_no)
                    continue
                if result.merged and leftover and not result.external:
                    result.message = f"CI 통과, {cfg['max_fix_rounds']}번 고친 뒤 남은 리뷰 지적 {leftover}건은 PR에 남기고 병합했어요"
                return result

            if round_no >= cfg["max_fix_rounds"]:
                return DeliveryResult(False, f"CI 실패가 {cfg['max_fix_rounds']}번 고친 뒤에도 남아 있어 멈췄어요", round_no)

            # CI·리뷰를 기다리는 사이 대표가 종료했으면 고치지 않는다
            if await self._left():
                return DeliveryResult(False, LEFT_MESSAGE, round_no, aborted=True)
            await self._say(
                f"수정 {round_no + 1}회차: CI 실패 {len(failures)}건, CodeRabbit 지적 {len(feedback)}건을 반영하고 있어요."
            )
            ok = await self.fixer(repo, branch, issue_number, failures, feedback)
            nochange = ok == NOCHANGE and not failures
            if not nochange and ok is not True:
                return DeliveryResult(False, "수정본을 만들거나 푸시하지 못했어요", round_no + 1)
            seen.update(f["id"] for f in feedback)
            if nochange:
                # 개발자가 보고 고칠 것이 없다고 판단했다: 지적은 PR에 남기고 병합 판단으로 간다
                await self._say(f"CodeRabbit 지적 {len(feedback)}건은 고칠 것이 없다고 판단해 PR에 남겨 둘게요.")
            else:
                round_no += 1

    async def _wait_for_checks(self, repo: str, pr_number: int) -> Dict[str, Any]:
        """CI가 끝나고 CodeRabbit 리뷰가 올 때까지 기다린다 (리뷰가 제한 시간 안에 안 오면 review_missing)"""
        cfg = _cfg()
        start = self._clock()
        while True:
            info = await self._call(self.github.get_pr_info, repo, pr_number)
            if info.get("merged"):
                return {"merged": True, "timed_out": False, "merge_sha": info.get("merge_sha") or ""}
            if info.get("state") == "closed":
                return {"closed": True, "timed_out": False}
            # 충돌한 PR은 CI가 돌지 않으므로 더 기다리지 않는다
            if info.get("mergeable") is False:
                return {"conflict": True, "timed_out": False}

            status = await self._call(self.github.get_ci_status, repo, info["head_sha"])
            elapsed = self._clock() - start

            # 검사가 하나도 안 보이면 등록될 시간을 준다 (그냥 "검사 없음"으로 보고 병합하지 않도록)
            ci_done = status["ci"] in ("success", "failure") or (
                # 충돌 여부를 아직 모르면 "검사 없음"으로 보지 않는다 (충돌해서 CI가 안 도는 것일 수 있다)
                status["ci"] == "none" and elapsed >= cfg["ci_grace"] and info.get("mergeable", True) is not None)
            review_missing = False
            if not self.use_review:
                review_done = True
            else:
                sha = info["head_sha"]
                # 리뷰는 PR당 한 번만 받는다: 앞 커밋에서 이미 받았으면 수정 커밋은 CI만 본다 (리뷰 한도를 아끼려고, 2026-12-18 대표 결정)
                if sha not in self._review_requested and await self._call(self.github.pr_reviewed, repo, pr_number):
                    self._review_waived.add(sha)
                if sha in self._review_waived:
                    review_done = True
                else:
                    if sha not in self._review_requested:
                        # 이 커밋이 올라온 뒤의 리뷰만 센다 (앞 커밋의 리뷰를 이 커밋의 리뷰로 보지 않게)
                        from datetime import datetime, timezone
                        since = await self._call(self.github.commit_time, repo, sha) or datetime.now(timezone.utc).isoformat()
                        # 이미 리뷰가 와 있으면(서버를 다시 켠 뒤 이어 감시하는 PR) 또 부르지 않는다
                        if not await self._call(self.github.review_arrived, repo, pr_number, since):
                            await self._call(self.github.add_comment, repo, pr_number, REVIEW_REQUEST)
                        self._review_requested[sha] = (self._clock(), since)
                    requested_at, since = self._review_requested[sha]
                    review_done = bool(await self._call(self.github.review_arrived, repo, pr_number, since))
                    if not review_done:
                        review_done, review_missing = await self._wait_out_review_limit(repo, pr_number, sha, cfg)
            if ci_done and review_done:
                return {**status, "timed_out": False, "review_missing": review_missing, "head_sha": info["head_sha"]}
            # CI 제한 시간은 CI가 끝나지 않을 때만 본다 (CI가 끝나고 리뷰 한도가 풀리기를 기다리는 동안은 넘어가지 않게)
            if not ci_done and elapsed >= cfg["ci_timeout"]:
                return {**status, "timed_out": True}
            await self._sleep(cfg["poll"])

    async def _wait_out_review_limit(self, repo: str, pr_number: int, sha: str, cfg: Dict[str, Any]) -> tuple:
        """리뷰가 아직 없을 때: CodeRabbit 한도 안내가 있으면 안내된 시각이 지난 뒤 다시 요청하고 기다린다.
        한도 안내 없이 제한 시간이 지나면 (끝남, 리뷰 없음)을 돌려준다. 그 밖에는 (안 끝남, False)"""
        from datetime import datetime, timezone
        requested_at, since = self._review_requested[sha]
        retry_at = self._review_retry.get(sha)
        if retry_at is None:
            minutes = await self._call(self.github.review_limit_minutes, repo, pr_number, since)
            if minutes is not None and self._review_limit_waits.get(sha, 0) < MAX_REVIEW_LIMIT_WAITS:
                # 안내된 시각에 1분 여유를 두고 다시 요청한다
                self._review_retry[sha] = time.monotonic() + (minutes + 1) * 60
                self._review_limit_waits[sha] = self._review_limit_waits.get(sha, 0) + 1
                logger.info(f"PR #{pr_number}: CodeRabbit 리뷰 한도, {minutes}분 뒤 다시 요청")
                await self._say(f"CodeRabbit 리뷰 한도에 걸려 {minutes}분 뒤에 다시 요청할게요(멈추지 않고 기다려요).")
                return False, False
        elif time.monotonic() >= retry_at:
            # 한도가 풀렸다: 다시 요청하고, 제한 시간은 이 요청부터 다시 센다
            await self._call(self.github.add_comment, repo, pr_number, REVIEW_REQUEST)
            self._review_retry.pop(sha, None)
            self._review_requested[sha] = (self._clock(), datetime.now(timezone.utc).isoformat())
            return False, False
        else:
            return False, False
        waited = self._clock() - requested_at
        if waited >= cfg["review_timeout"]:
            # 제한 시간이 지나도 CodeRabbit이 아직 리뷰하는 중이면 더 기다린다 (상한까지)
            if waited < cfg["review_progress_timeout"] and await self._call(self.github.review_in_progress, repo, pr_number):
                return False, False
            return True, True
        return False, False

    async def _merge(self, repo: str, pr_number: int, round_no: int, checked_sha: str = "") -> Optional[DeliveryResult]:
        """CI와 리뷰를 확인한 커밋(checked_sha)을 병합한다. 그 사이 기본 브랜치와 충돌했거나 새 커밋이 올라왔으면 None (부른 쪽이 처음부터 다시 본다)"""
        info = await self._pr_info(repo, pr_number)
        if info.get("merged"):
            return DeliveryResult(True, "PR이 이미 병합되어 있어요", round_no, merge_sha=info.get("merge_sha") or "", external=True)
        if info.get("mergeable") is False or (checked_sha and info.get("head_sha") != checked_sha):
            return None
        for last in (False, False, True):
            # CI·리뷰·디자인 QA를 기다리거나 오류로 쉬는 사이 대표가 옮겼을 수 있어 병합할 때마다 다시 본다
            if await self._left():
                return DeliveryResult(False, LEFT_MESSAGE, round_no, aborted=True)
            try:
                # 이미 병합됐으면 그대로 성공을 돌려주는 호출이라 다시 불러도 안전하다
                result = await asyncio.to_thread(self.github.squash_merge_pr, repo, pr_number, checked_sha)
                break
            except Exception as e:
                if last:
                    raise
                logger.warning(f"PR 감시: 병합 호출 실패, 다시 시도합니다: {e}")
                await self._sleep(RETRY_WAITS[0])
                # 요청 한도라면 여기서 풀릴 때까지 기다린다
                await self._call(self.github.get_pr_info, repo, pr_number)
        if result.get("merged"):
            return DeliveryResult(True, "CI 통과, 리뷰 지적 없음: PR을 병합했어요", round_no, merge_sha=result.get("sha") or "")
        info = await self._pr_info(repo, pr_number)
        if info.get("mergeable") is False or (checked_sha and info.get("head_sha") != checked_sha):
            return None
        return DeliveryResult(False, f"병합하지 못했어요: {result.get('message', '')}", round_no)
