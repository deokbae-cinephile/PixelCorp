"""
오케스트레이터가 다루는 작업 단위와, 서버가 이슈 코멘트에 남기는 머리말(복구 순찰이 상태를 알아보는 표식) 상수
"""

import asyncio
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from logger import get_logger

logger = get_logger("orchestrator")

# 띄워 둔 백그라운드 작업 (참조를 남기지 않으면 끝나기 전에 사라질 수 있고 예외도 묻힌다)
_background: set = set()


def log_failure(job: "asyncio.Task") -> None:
    """끝난 백그라운드 작업의 예외를 로그로 남긴다 (done 콜백용, 취소는 실패로 보지 않는다)"""
    if not job.cancelled() and job.exception() is not None:
        logger.warning(f"백그라운드 작업 실패: {job.exception()!r}")


def spawn(coro) -> "asyncio.Task":
    """백그라운드 작업을 띄우고 끝날 때까지 참조를 들고 있는다. 실패하면 로그를 남긴다"""
    job = asyncio.create_task(coro)
    _background.add(job)
    job.add_done_callback(_background.discard)
    job.add_done_callback(log_failure)
    return job


def issue_is_closed(issue) -> bool:
    """대표가 종료한 이슈인지 (GitHub 이슈가 닫혔거나 종료 라벨). 읽은 값이 이상하면 열린 것으로 본다"""
    labels = issue.get("labels") if isinstance(issue, dict) else None
    return isinstance(issue, dict) and (issue.get("state") == "closed" or (isinstance(labels, list) and "stage/closed" in labels))


def stage_of(issue) -> str:
    """이슈의 단계 라벨 이름 (없으면 빈 문자열). 없앤 옛 라벨은 지금 단계 이름으로 바꿔 돌려준다"""
    labels = issue.get("labels") if isinstance(issue, dict) else None
    stage = next((l.split("/", 1)[1] for l in labels if l.startswith("stage/")), "") if isinstance(labels, list) else ""
    return LEGACY_STAGES.get(stage, stage)


class Stage(str, Enum):
    """서버가 실행하는 단계 (종료는 서버가 할 일이 없어 제외)"""
    PENDING = "pending"          # 대기: 차례를 기다리는 줄 (등록순, 중요도 높음만 맨 앞). 대표가 직접 옮긴 것은 보류
    KICKOFF = "kickoff"          # 착수: 대표가 등록한 이슈만. 개발자가 이슈를 확인하고 필요하면 대표에게 객관식으로 묻는다
    DEVELOPMENT = "development"  # 개발: 개발자가 구현·검사 → PR
    QA = "qa"                    # QA: CI·CodeRabbit 리뷰·디자인 QA를 보고 개발자가 고친다 → 통과하면 병합·릴리스 → 종료


# 없앤 단계 라벨이 남은 이슈를 옮길 곳 (다시 열린 옛 이슈 등): 옛 기획 및 디자인 → 착수, 옛 디자인 명세 → 개발, 옛 배포 → QA
LEGACY_STAGES = {"planning": "kickoff", "design": "development", "deploy": "qa"}
# 코멘트에 쓰는 단계의 화면 이름
STAGE_NAMES = {"pending": "대기", "kickoff": "착수", "development": "개발", "qa": "QA"}
# 줄 서는 차례 (작을수록 먼저). 높음만 맨 앞이고 보통·낮음은 구분 없이 등록순이다 (v3.0.0 대표 결정)
PRIORITY_ORDER = {"높음": 0, "보통": 1, "낮음": 1}
HIGH_PRIORITY = "높음"
# 서버가 스스로 넘기지 못해 대표가 봐야 하는 이슈에 붙이는 라벨 (카드에 "멈춤"으로 보이고, 복구 순찰이 다시 시작하지 않는다).
# 대표가 카드를 옮기면 지운다
STOPPED_LABEL = "status/stopped"
# 대표가 카드를 대기로 옮겨 보류한 이슈에 붙이는 라벨. 다른 칸으로 옮기면 지운다. 이 라벨이 있으면 어떤 경로로도 시작하지 않는다
HOLD_LABEL = "status/hold"
# 착수 단계 코멘트: 시작 표시(소요 시간 계산의 기준), 개발자의 객관식 질문, 대표 답변
KICKOFF_STARTED = "▶️ **착수**"
# 기획자가 있던 때의 착수 시작 표시 (옛 이슈의 소요 시간을 계산하려고 함께 알아본다)
LEGACY_KICKOFF_STARTED = "▶️ **기획**"
# 기획자·디자이너가 있던 때의 디자인 단계 표시 (옛 이슈의 소요 시간 계산용)
DESIGN_STARTED = "🎨 **디자인**"
# 개발자가 실제로 구현을 시작할 때 남기는 표식: 착수 뒤 앞 작업을 기다린 시간을 개발과 나눠 센다 (wavve-copy #11)
DEV_STARTED = "🛠️ **개발**"
# 착수를 마치고 개발로 넘긴 표식: 그 뒤 개발 시작 전까지는 앞 작업을 기다린 대기로 센다
KICKOFF_DONE = "☑️ **착수 완료**"
QUESTION_HEADER = "## ❓ 착수 질문"
ANSWER_HEADER = "## 💬 대표 답변"
# 기획자가 있던 때의 기획서 (옛 이슈가 착수를 거쳤는지 알아보는 표식)
PLAN_HEADER = "## 📋 기획서"
# 대표가 봐야 해서 멈췄다는 코멘트 머리말
BOSS_STOP_HEADER = "## ⚠️ 대표 확인이 필요해 멈췄어요"


# 복구 순찰: 끊긴 작업을 찾아 다시 시작하는 주기(초)와, 한 이슈·단계를 자동으로 다시 시작하는 최대 횟수
RECOVERY_INTERVAL_SECONDS = float(os.getenv("RECOVERY_INTERVAL_SECONDS", "600"))
RECOVERY_START_DELAY_SECONDS = float(os.getenv("RECOVERY_START_DELAY_SECONDS", "20"))
MAX_RECOVERY_ATTEMPTS = 3
# 복구 순찰이 남기는 코멘트 머리말
RECOVERY_GIVE_UP_HEADER = "## ⚠️ 자동 재시도를 멈췄어요"
# PR 병합·릴리스가 끝났다는 코멘트 머리말 (복구 순찰이 "개발은 끝났고 다음 칸으로만 못 넘긴 이슈"를 알아보는 표식)
DEPLOYED_HEADER = "## ✅ 배포를 마쳤어요"
# 봇 PR 자동 수정: 감시 목록 키 머리말과, 수정을 포기했다는 PR 코멘트 머리말 (다시 고치지 않는 표식)
BOT_FIX_PREFIX = "bot:"
BOT_FIX_STOPPED_HEADER = "## ⚠️ 봇 PR 자동 수정을 멈췄어요"
# QA를 통과해 병합하고 종료했다는 코멘트 머리말 (다음 단계로 넘어갈지 판단하는 표식)
MERGED_HEADER = "## ✅ 병합하고 종료했어요"
# 규칙 문답에 기록할 것이 없어 PR 없이 문서 이슈를 닫았다는 코멘트 머리말
QNA_SKIPPED_HEADER = "## ✅ 기록할 문답이 없어 종료했어요"
# v2.0.0 전 병합 뒤 자동 QA가 실패했다는 코멘트에 든 문구 (그 뒤 새 PR이 없으면 아직 고치지 못한 이슈다)
_AUTO_QA_FAILED = "자동 QA: 병합 뒤 기본 브랜치 CI가 실패"
# 대표가 카드를 개발 칸으로 다시 옮겼다는 코멘트: PR 수정 횟수를 여기서부터 새로 센다 (한도를 다 쓴 PR도 다시 진행할 수 있게)
MANUAL_RESTART_PREFIX = "🔁 **다시 진행**"
MANUAL_RESTART_NOTE = f"{MANUAL_RESTART_PREFIX}: 대표가 다시 진행했어요. PR 수정 횟수를 새로 셀게요."
# 대표가 카드를 직접 대기로 옮겼다는 코멘트 (복구 순찰이 보류 중인 이슈를 다시 시작하지 않는 표식)
HOLD_PREFIX = "⏸️ **보류**"
HOLD_NOTE = f"{HOLD_PREFIX}: 대표가 카드를 대기로 옮겼어요. 착수·개발로 옮기면 다시 시작해요."
# 같은 이슈가 같은 단계를 연쇄로 다시 도는 최대 횟수 (재작업 무한 반복 방지)
MAX_CHAIN_PER_STAGE = 3


@dataclass
class Task:
    """에이전트 작업"""
    stage: Stage
    issue_number: int
    repo_owner: str
    repo_name: str
    # 차례: 중요도(PRIORITY_ORDER 값)가 작은 것부터, 같으면 먼저 등록된 순번(seq)부터.
    # seq는 이슈마다 하나라 단계가 바뀌어도 그대로다 (먼저 등록한 이슈가 착수·개발을 먼저 끝낸다)
    priority: int = 1
    seq: int = 0

    def key(self) -> str:
        """작업 식별 키 (중복 제거용)"""
        # 저장소가 다르면 이슈 번호가 같아도 다른 작업이므로 저장소를 키에 포함
        return f"{self.repo_owner}/{self.repo_name}:{self.stage.value}:{self.issue_number}"


class PriorityTaskQueue:
    """중요도 순 작업 큐 (asyncio.Queue와 같은 put·get·task_done·join).
    중요도가 높은 것(PRIORITY_ORDER 값이 작은 것)부터, 같으면 먼저 들어온 것부터 꺼낸다"""

    def __init__(self):
        import asyncio
        self._items: list = []
        self._unfinished = 0
        self._seq = 0
        self._changed = asyncio.Event()
        self._done = asyncio.Event()
        self._done.set()

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    async def put(self, task: "Task") -> None:
        if not task.seq:
            task.seq = self.next_seq()
        self._items.append(task)
        self._unfinished += 1
        self._done.clear()
        self._changed.set()

    async def get(self, ready=None) -> "Task":
        """차례가 가장 앞선 작업. ready(작업)가 거짓인 작업은 건너뛴다(앞 PR을 기다리는 개발 등):
        그 작업 때문에 다른 저장소의 작업이나 중요도 높은 이슈까지 줄 전체가 멈추지 않게 한다"""
        while True:
            candidates = [t for t in self._items if ready is None or ready(t)]
            if candidates:
                best = min(candidates, key=lambda t: (t.priority, t.seq))
                self._items.remove(best)
                return best
            # 넣을 때 깨어난다. 준비 조건은 시간이 지나 바뀌므로 부르는 쪽(워커)이 시간 제한을 두고 다시 부른다
            self._changed.clear()
            await self._changed.wait()

    def task_done(self) -> None:
        self._unfinished = max(0, self._unfinished - 1)
        if self._unfinished == 0:
            self._done.set()

    async def join(self) -> None:
        await self._done.wait()

    def qsize(self) -> int:
        return len(self._items)

    def remove_issue(self, owner: str, name: str, issue_number: int) -> int:
        """줄 서 있는 그 이슈의 작업을 모두 뺀다 (종료한 이슈). 뺀 개수"""
        kept = [t for t in self._items if (t.repo_owner, t.repo_name, t.issue_number) != (owner, name, issue_number)]
        removed = len(self._items) - len(kept)
        self._items = kept
        # 뺀 작업은 처리할 일이 없으므로 끝난 것으로 센다 (join이 영영 기다리지 않게)
        for _ in range(removed):
            self.task_done()
        return removed

    def reprioritize(self, repo: str, issue_number: int, priority: int) -> bool:
        """줄 서 있는 그 이슈의 작업 중요도를 바꾼다 (바꾼 게 있으면 True)"""
        owner, name = repo.split("/", 1)
        hit = False
        for t in self._items:
            if (t.repo_owner, t.repo_name, t.issue_number) == (owner, name, issue_number):
                t.priority, hit = priority, True
        return hit


# 코멘트 제목을 해요체로 바꾸기 전(2026-12-15)의 옛 제목. 이미 달린 코멘트도 같은 표식으로 알아본다 (새 제목 → 옛 제목)
LEGACY_HEADERS = {
    RECOVERY_GIVE_UP_HEADER: "## ⚠️ 자동 재시도 중단",
    DEPLOYED_HEADER: "## ✅ 배포 완료",
    BOT_FIX_STOPPED_HEADER: "## ⚠️ 봇 PR 자동 수정 중단",
    # v2.0.0 전에는 병합 뒤 기본 브랜치 CI를 확인하고 종료했다
    MERGED_HEADER: "## ✅ 자동 QA를 통과했어요",
    "## ↩️ 대기로 돌려보냈어요": "## ↩️ 대기로 이동",
    "## 🏗️ 저장소 설정을 마쳤어요": "## 🏗️ 저장소 설정 완료",
    "## 🏗️ 개발 뼈대를 병합했어요": "## 🏗️ 개발 뼈대 병합",
    "## 🏗️ AGENTS.md를 준비했어요": "## 🏗️ AGENTS.md 준비",
    "## 🏗️ 기본 문서를 준비했어요": "## 🏗️ 기본 문서 준비",
    "## 🏗️ 프로젝트 문서를 작성하고 있어요": "## 🏗️ 문서 작성 시작",
    "## 🗺️ 로드맵 작업을 등록했어요": "## 🗺️ 로드맵 작업 등록",
}


def has_header(body: str, header: str) -> bool:
    """코멘트가 이 제목으로 시작하는지 (옛 제목으로 달린 코멘트도 같은 것으로 본다)"""
    old = LEGACY_HEADERS.get(header)
    return body.startswith(header) or bool(old and body.startswith(old))


def normalize_header(line: str) -> str:
    """옛 제목이면 지금 제목으로 바꿔 돌려준다 (진행 단계 판단용)"""
    return next((new for new, old in LEGACY_HEADERS.items() if line == old), line)


def held_by_comment(comments: list) -> bool:
    """보류 라벨이 없던 때의 보류: 보류 코멘트 뒤에 서버가 다시 시작한 표식이 없으면 보류다 (대기 칸 이슈에만 쓴다)"""
    started = (KICKOFF_STARTED, LEGACY_KICKOFF_STARTED, DESIGN_STARTED, DEV_STARTED, MANUAL_RESTART_PREFIX)
    held = False
    for c in comments:
        body = c.get("body") or ""
        if body.startswith(HOLD_PREFIX):
            held = True
        elif body.startswith(started):
            held = False
    return held


def moment(iso) -> "datetime | None":
    """ISO 시각을 읽는다 (비었거나 틀리면 None, 시간대가 없으면 UTC)"""
    try:
        at = datetime.fromisoformat(str(iso).replace("Z", "+00:00")) if iso else None
    except ValueError:
        return None
    return at.replace(tzinfo=timezone.utc) if at and not at.tzinfo else at


def merged_round(comments: list, pull, developing: bool = False) -> bool:
    """가장 최근 회차가 병합으로 끝났는지. pull은 이 이슈의 최근 에이전트 PR(없으면 배포 코멘트로 판단한다).
    그 PR 뒤에 새 개발을 시작했거나 옛 자동 QA가 실패했으면 아직 끝나지 않은 새 회차다.
    developing=True(개발 칸)면 대표가 다시 옮긴 것도 새 회차로 본다"""
    if pull:
        if not pull.get("merged"):
            return False
        opened = moment(pull.get("created_at"))
        later = [c for c in comments if opened and (at := moment(c.get("created_at"))) and at > opened]
    else:
        deployed = [i for i, c in enumerate(comments) if has_header(c.get("body") or "", DEPLOYED_HEADER)]
        if not deployed:
            return False
        later = comments[deployed[-1] + 1:]
    restarted = (DEV_STARTED, MANUAL_RESTART_PREFIX, KICKOFF_STARTED) if developing else (DEV_STARTED,)
    return not any((c.get("body") or "").startswith(restarted) or _AUTO_QA_FAILED in (c.get("body") or "") for c in later)
