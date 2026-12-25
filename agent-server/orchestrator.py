"""
PixelCorp Agent Orchestrator
라벨 변경 → 에이전트 매핑, 작업 큐 관리, 실제 에이전트 실행

이슈별 잠금(per-issue lock)으로 동시 진행을 방지하고,
중복 작업을 걸러낸다.
5단계(대기 → 착수 → 개발 → QA → 종료)를 다룬다 (v2.0.0, 에이전트는 개발자 하나).
- 대기: 차례를 기다리는 줄. 등록순이고 중요도 높음만 맨 앞에 선다(대표가 직접 옮긴 것은 보류).
- 착수: 대표가 등록한 이슈만. 개발자가 이슈를 확인해 필요하면 대표에게 객관식으로 묻고(routers/kickoff가 답을 받는다) 개발로 넘긴다.
  ROADMAP 작업은 착수 없이 대기에서 바로 개발로 간다.
- 개발: 개발자가 이슈와 대표 답변대로 구현해 PR을 올리면 라벨을 stage/qa로 옮긴다.
- QA: CI·CodeRabbit 리뷰·디자인 QA를 보고 개발자가 고친다. 모두 통과하면 병합·릴리스하고 종료한다.
서버가 스스로 넘기지 못하면 그 칸에 둔 채 "멈춤" 라벨을 붙이고 대표에게 알린다(대표가 카드를 옮기면 다시 진행).
에이전트가 단계 라벨을 바꾸면 웹훅 없이도 다음 에이전트를 이어서 실행한다.
복구 순찰은 recovery.py, 병합 뒤 처리(종료·점검 이슈·봇 PR 수정)는 after_merge.py에 있고 이 클래스가 물려받는다.
"""

import asyncio
import os
import time
from dotenv import load_dotenv
from typing import Dict, Any, List, Optional, Set
import onboarding
from llm.client import LLMClient
from git_client.client import GitHubClient, RateLimited
from cache.sqlite_cache import SQLiteCache, AgentResult
import mac_notify
import agent_runner
from contextlib import nullcontext
from delivery import RETRY_WAITS
from logger import get_logger
from redact import redact

# print 대신 구조화 로거로 남겨 logs/backend.log에서 찾을 수 있게 한다
logger = get_logger("orchestrator")


def fix_rounds_so_far(comments: List[Dict[str, Any]], pr_number: int) -> int:
    """이 PR을 올린 뒤 남긴 "수정 N회차" 코멘트 중 가장 큰 N (없으면 0)"""
    import re
    started = False
    rounds = 0
    for c in comments:
        body = c.get("body") or ""
        # 해요체로 바꾸기 전 문구("올렸습니다")로 남은 코멘트도 센다
        if f"PR #{pr_number}을 올렸어요" in body or f"PR #{pr_number}을 올렸습니다" in body:
            started, rounds = True, 0
        elif not started and f"PR #{pr_number} 감시를 이어서" in body:
            # PR을 올린 직후 서버가 꺼져 "올렸어요" 코멘트가 없는 PR
            started = True
        # 대표가 카드를 다시 옮겼으면 그 뒤부터 새로 센다 (옛 문구 "개발 및 배포로 옮겼어요"도 같은 머리말)
        if started and body.startswith(MANUAL_RESTART_PREFIX):
            rounds = 0
        # 디자인 QA 수정은 따로 세므로 넣지 않는다
        m = re.search(r"(?<!디자인 )수정 (\d+)회차", body)
        if started and m:
            rounds = max(rounds, int(m.group(1)))
    return rounds

# 라우터·테스트가 orchestrator에서 가져다 쓰는 이름 (작업 정의는 task_types로 옮겼다)
__all__ = [
    "Orchestrator", "orchestrator", "Stage", "Task",
    "MAX_CHAIN_PER_STAGE", "MAX_RECOVERY_ATTEMPTS", "BOT_FIX_STOPPED_HEADER", "DEPLOYED_HEADER",
]

# 모듈 맨 아래에서 전역 인스턴스를 만들 때 GITHUB_TOKEN 등이 이미 읽혀 있어야 하므로 여기서 먼저 로드한다
load_dotenv()


from task_types import (
    MANUAL_RESTART_PREFIX, LEGACY_STAGES, PRIORITY_ORDER, HIGH_PRIORITY, PriorityTaskQueue,
    BOT_FIX_STOPPED_HEADER, BOSS_STOP_HEADER, DEPLOYED_HEADER, MAX_CHAIN_PER_STAGE, MAX_RECOVERY_ATTEMPTS,
    HOLD_LABEL, HOLD_PREFIX, KICKOFF_STARTED, LEGACY_KICKOFF_STARTED, PLAN_HEADER, QNA_SKIPPED_HEADER, STAGE_NAMES, STOPPED_LABEL, Stage, Task,
    has_header, held_by_comment, issue_is_closed, log_failure, merged_round, moment, spawn, stage_of,
)
from recovery import RecoveryMixin
from after_merge import AfterMergeMixin
from project_flow import ProjectMixin
import project_flow


# 실패 코멘트에 쓰는 단계의 화면 이름
_STAGE_NAMES = STAGE_NAMES
# 맨 앞에 서는 중요도의 차례 값
_HIGH = PRIORITY_ORDER[HIGH_PRIORITY]
# QA 칸의 작업(PR 감시 붙이기)은 모델을 쓰지 않고 바로 끝나므로 줄의 맨 앞에서 처리한다
_QA_TURN = -1
# 착수 질문 맥 알림은 이만큼 기다렸다가 아직 답을 기다릴 때만 보낸다 (바로 답한 질문에 늦은 알림이 가지 않게, v3.10.0)
QUESTION_NOTIFY_DELAY = float(os.getenv("QUESTION_NOTIFY_DELAY_SECONDS", "90"))

class Orchestrator(RecoveryMixin, AfterMergeMixin, ProjectMixin):
    """에이전트 오케스트레이터 (이슈별 잠금 + 착수 질문 대기 + SQLite 캐시 포함)"""

    def __init__(self):
        # 작업 큐: 등록순이고 중요도 높음만 맨 앞 (PriorityTaskQueue)
        self.task_queue = PriorityTaskQueue()
        # 이슈의 등록 순번 ("저장소#번호" → 순번). 단계가 바뀌어도 같은 순번으로 줄을 서 먼저 등록한 이슈가 먼저 끝난다
        self._issue_seq: Dict[str, int] = {}
        # 앞 PR을 기다리느라 미룬 개발 작업이 처음 미뤄진 시각 (작업 키 → 시각). 너무 오래면 기다리지 않는다
        self._blocked_since: Dict[str, float] = {}
        self.running = False
        self.llm = LLMClient()
        self.github = GitHubClient()

        # SQLite 기반 영구 캐시 (서버 재시작 후에도 상태 유지)
        self.cache = SQLiteCache()

        # 이슈별 에이전트 결과 저장 (메모리 캐시, 이전 단계의 출력물을 다음 에이전트에 전달)
        # 키는 "owner/repo#번호" (이슈 번호는 저장소마다 겹친다)
        self.issue_results: Dict[str, Dict[str, Any]] = {}

        # 이슈별 잠금 (동시 진행 방지)
        self._issue_locks: Dict[str, asyncio.Lock] = {}

        # 저장소별 작업 폴더 잠금: 개발·PR 수정·디자인 QA 캡처는 같은 폴더를 써서 한 번에 하나만 돈다
        self._workspace_locks: Dict[str, asyncio.Lock] = {}

        # 큐에 이미 추가된 작업 키 (중복 방지)
        self._queued_tasks: Set[str] = set()

        # 진행 중인 PR 감시(QA 단계의 CI·리뷰 반영·병합) 작업. 이슈당 하나만 둔다
        self._deliveries: Dict[str, asyncio.Task] = {}
        # PR 감시를 시작한 시각 (현황에 함께 보낸다)
        self._delivery_since: Dict[str, float] = {}
        # 새 프로젝트 준비(뼈대·문서·디자인 기준·ROADMAP)를 진행 중인 계획 이슈 (현황에서 PR 감시와 구분해 보여 준다)
        self._preparing: set = set()
        # 새 프로젝트의 디자인 기준(DESIGN.md)을 개발자가 쓰는 중인 계획 이슈
        self._designing: set = set()
        # 잠시 뒤 보낼 착수 질문 알림 (테스트에서 기다릴 수 있게 들고 있는다)
        self._question_alerts: set = set()

        # 연쇄 실행 횟수 (저장소#이슈:단계 → 횟수). 사용자가 직접 단계를 옮기면 그 이슈의 횟수를 지운다
        self._chain_counts: Dict[str, int] = {}

        # 모델이 PR을 고치는 중인 이슈 ("저장소#번호")
        self._fixing: Set[str] = set()
        # 복구 순찰이 다시 시작한 횟수 ("저장소#번호:단계" → 횟수). 단계가 바뀌면 그 이슈 기록을 지운다
        self._recovery_attempts: Dict[str, int] = {}
        # 다음 단계(또는 남은 1단계 작업)를 만드는 중인 계획 이슈: 순찰과 병합 뒤 처리가 겹쳐 두 번 만들지 않게
        self._finishing_stages: Set[str] = set()

        # 지금 실행 중인 작업과 시작 시각 (대시보드의 지금 하는 일에 쓴다)
        self._current: Optional[Dict[str, Any]] = None
        # 지금 실행 중인 에이전트
        self._current_agent: Any = None

    def status(self) -> Dict[str, Any]:
        """대시보드용 작업 현황: 실행 중인 작업, 줄 서 있는 이슈와 PR 감시 중인 이슈(둘 다 저장소#번호)"""
        # 작업 키는 "owner/repo:단계:번호" 형식이다
        queued = [f"{k.split(':')[0]}#{k.split(':')[-1]}" for k in self._queued_tasks]
        return {
            # step은 옛 기획·디자인 단계의 문서 구분이라 v2.0.0부터 항상 None (응답 형식 호환)
            "current": {**self._current, "step": None} if self._current else None,
            "queued": sorted(queued),
            "deliveries": [k for k, job in self._deliveries.items() if not job.done()],
            # 지금 모델이 PR을 고치는 중인 이슈 (서버 재시작 보호가 이것도 작업 중으로 본다)
            "fixing": sorted(self._fixing),
            # 병합 뒤 자동 QA는 v2.0.0에서 없앴다 (응답 형식 호환으로 빈 목록)
            "verifying": [],
            "preparing": sorted(self._preparing),
            "designing": sorted(self._designing),
            "delivery_since": dict(self._delivery_since),
            "github_remaining": self.github.remaining_requests(),
        }

    @staticmethod
    def issue_key(repo: str, issue_number: int) -> str:
        """저장소까지 포함한 이슈 식별자 (예: owner/repo#3)"""
        return f"{repo}#{issue_number}"

    def drop_queued(self, repo: str, issue_number: int) -> None:
        """줄 서 있는 이 이슈의 작업을 뺀다 (대표가 카드를 옮기거나 종료했을 때)"""
        owner, _, name = repo.partition("/")
        self.task_queue.remove_issue(owner, name, issue_number)
        # 작업 키는 "owner/repo:단계:번호"
        mine = lambda k: k.startswith(f"{repo}:") and k.endswith(f":{issue_number}")
        self._queued_tasks = {k for k in self._queued_tasks if not mine(k)}
        for k in [k for k in self._blocked_since if mine(k)]:
            del self._blocked_since[k]

    def hold_issue(self, repo: str, issue_number: int) -> None:
        """보류: 줄에서 빼고 등록 순번을 지운다 (다시 시작하면 맨 뒤부터)"""
        self.drop_queued(repo, issue_number)
        self._issue_seq.pop(self.issue_key(repo, issue_number), None)

    def clear_records(self, repo: str, issue_number: int) -> None:
        """종료된 이슈의 기록을 지운다 (결과 DB·메모리 결과·잠금·연쇄 횟수가 계속 쌓이지 않도록)"""
        key = self.issue_key(repo, issue_number)
        self.issue_results.pop(key, None)
        self._issue_seq.pop(key, None)
        lock = self._issue_locks.get(key)
        # 실행 중인 작업이 잡고 있는 잠금은 지우지 않는다
        if lock is not None and not lock.locked():
            self._issue_locks.pop(key, None)
        for k in [k for k in self._chain_counts if k.startswith(f"{key}:")]:
            del self._chain_counts[k]
        for k in [k for k in self._recovery_attempts if k.startswith(f"{key}:")]:
            del self._recovery_attempts[k]
        self.drop_queued(repo, issue_number)
        try:
            self.cache.delete(issue_number, repo=repo)
        except Exception as e:
            logger.warning(f"결과 기록 정리 실패 (무시): {e}")

    def forget_issue(self, repo: str, issue_number: int) -> None:
        """대표가 종료한 이슈: 기록을 지우고, 진행 중인 PR 감시와 실행기(OpenCode 컨테이너)도 멈춘다.
        다시 열어 재작업하면 이전 단계 결과 없이 새로 시작한다"""
        self.clear_records(repo, issue_number)
        key = self.issue_key(repo, issue_number)
        job = self._deliveries.get(key)
        if job is not None and not job.done():
            job.cancel()
        try:
            agent_runner.cancel(key)
        except Exception as e:
            logger.warning(f"실행기 취소 실패 (무시): {e}")

    def workspace_lock(self, repo: str) -> asyncio.Lock:
        """저장소의 작업 폴더 잠금"""
        return self._workspace_locks.setdefault(repo, asyncio.Lock())

    async def _read(self, fn, *args):
        """대표의 뜻(보류·종료·카드 이동)을 확인하는 GitHub 조회. 일시 오류는 간격을 늘리며 다시 읽고, 요청 한도는 풀릴 때까지 기다린다.
        끝내 읽지 못하면 예외를 던진다: 부른 쪽은 모르는 채로 진행하지 않고 복구 순찰에 맡긴다"""
        for pause in (*RETRY_WAITS, None):
            try:
                return await asyncio.to_thread(fn, *args)
            except Exception as e:
                if pause is None:
                    raise
                if isinstance(e, RateLimited):
                    pause = e.wait + 5
                logger.warning(f"이슈 상태 조회 실패, {int(pause)}초 뒤 다시 읽습니다: {e}")
            await asyncio.sleep(pause)

    async def _card_in(self, repo: str, issue_number: int, stage: str) -> bool:
        """카드가 아직 그 칸에 있는지 (종료·보류했거나 다른 칸으로 옮겼으면 False).
        끝내 읽지 못해도 False: 옮겼는지 모르는 채 결과를 반영하지 않는다 (올라간 PR과 남은 칸은 복구 순찰이 이어 간다)"""
        try:
            issue = await self._read(self.github.get_issue, repo, issue_number)
        except Exception as e:
            logger.warning(f"카드 위치를 확인하지 못해 반영하지 않습니다 (복구 순찰이 이어 감, 이슈 #{issue_number}): {e}")
            return False
        return not issue_is_closed(issue) and HOLD_LABEL not in (issue.get("labels") or []) and stage_of(issue) in ("", stage)

    async def _held(self, repo: str, issue: Dict[str, Any], issue_number: int) -> bool:
        """대표가 보류한 이슈인지 (라벨, 라벨이 없던 때의 이슈는 대기 칸의 보류 코멘트). 끝내 읽지 못하면 예외"""
        if HOLD_LABEL in (issue.get("labels") or []):
            return True
        if stage_of(issue) not in ("", "pending"):
            return False
        return held_by_comment(await self._read(self.github.get_comments, repo, issue_number))

    def _get_issue_lock(self, repo: str, issue_number: int) -> asyncio.Lock:
        """이슈 잠금 반환 (없으면 생성). 다른 저장소의 같은 번호 이슈와 서로 막지 않도록 저장소별로 둔다"""
        key = self.issue_key(repo, issue_number)
        if key not in self._issue_locks:
            self._issue_locks[key] = asyncio.Lock()
        return self._issue_locks[key]

    async def start(self):
        """오케스트레이터 시작"""
        self.running = True

        # 서버 재시작 시 SQLite 캐시에서 이전 결과 로드
        self._load_cache_to_memory()

        # 작업 큐에서 작업을 가져와서 에이전트 실행
        spawn(self._worker())
        # 재시작·장애로 끊긴 작업을 스스로 찾아 이어서 한다 (사람이 칸을 다시 옮기지 않아도 되게)
        spawn(self._recovery_loop())

    def _load_cache_to_memory(self):
        """SQLite 캐시에서 메모리로 결과 로드 (서버 재시작 시 복원)"""
        try:
            all_results = self.cache.get_all(limit=1000)

            for entry in all_results:
                issue_num = entry.get('issue_number')
                stage = entry.get('stage')
                if issue_num and stage:
                    # 저장소가 빈 예전 기록은 "#번호" 키가 되어 어느 저장소 이슈와도 섞이지 않는다
                    key = self.issue_key(entry.get('repo', ''), issue_num)
                    self.issue_results.setdefault(key, {})[stage] = {
                        'status': entry.get('status', 'unknown'),
                        'output': entry.get('output', {}),
                        'duration_ms': entry.get('duration_ms', 0),
                        'timestamp': entry.get('timestamp', '')
                    }

            if all_results:
                logger.info(f"SQLite 캐시에서 {len(all_results)}개 결과 로드")
        except Exception as e:
            logger.warning(f"캐시 로드 실패 (무시하고 계속): {e}")

    async def stop(self):
        """오케스트레이터 중지"""
        self.running = False

    async def _worker(self):
        """작업 큐를 처리하는 워커"""
        while self.running:
            try:
                # 앞 PR을 기다려야 하는 개발은 건너뛰고 지금 할 수 있는 일부터 한다 (1초마다 다시 본다)
                task = await asyncio.wait_for(self.task_queue.get(self._ready), timeout=1.0)
                self._blocked_since.pop(task.key(), None)

                # 이슈별 잠금 획득 (동시 진행 방지)
                lock = self._get_issue_lock(f"{task.repo_owner}/{task.repo_name}", task.issue_number)
                async with lock:
                    self._current = {
                        "repo": f"{task.repo_owner}/{task.repo_name}",
                        "issue": task.issue_number,
                        "stage": task.stage.value,
                        "priority": task.priority,
                        "started_at": time.time(),
                    }
                    try:
                        await self._execute_task(task)
                    finally:
                        self._current = None
                        self._current_agent = None
                        # 실패해도 대기열 표시를 지운다 (남으면 같은 작업을 다시 시작해도 "중복"으로 무시되고, 현황에도 계속 남는다)
                        # 도는 사이 카드를 옮겨 같은 작업이 새로 줄을 섰으면 그 표시는 둔다
                        if not any(t.key() == task.key() for t in self.task_queue._items):
                            self._queued_tasks.discard(task.key())
                        self.task_queue.task_done()

            except asyncio.TimeoutError:
                continue
            except Exception as e:
                logger.warning(f"작업 처리 중 오류: {e}")

    # 앞 PR 감시를 기다리는 최대 시간: 감시가 멈추지 않고 늘어져도 그 저장소의 개발이 영영 서지 않게 한다
    OPEN_PULL_WAIT_SECONDS = 3600

    def _ready(self, task: Task) -> bool:
        """이 작업을 지금 시작해도 되는지. 개발은 같은 저장소의 다른 이슈 PR이 병합(또는 멈춤)된 뒤 최신 main에서 시작한다.
        병합 전 main에서 갈라지면 PR끼리 충돌한다 (리허설: #15가 #28 병합 전에 시작해 충돌).
        기다리는 동안에도 다른 저장소의 작업, 착수, 중요도 높은 이슈는 먼저 진행된다"""
        if task.stage != Stage.DEVELOPMENT:
            return True
        repo = f"{task.repo_owner}/{task.repo_name}"
        own = f"{repo}#{task.issue_number}"
        # 작업 폴더를 쓰는 일(PR 수정·캡처)이 도는 동안은 시간과 관계없이 미룬다. 여기서 미루면 다른 저장소의 일은 먼저 돈다
        if self.workspace_lock(repo).locked():
            return False
        others = [k for k, job in self._deliveries.items() if k.startswith(f"{repo}#") and k != own and not job.done()]
        # 종료로 감시가 취소돼도 PR 수정(실행기 스레드)은 끝까지 돌며 공용 작업 폴더에 결과를 쓴다: 끝날 때까지 기다린다
        others += [k for k in self._fixing if k.startswith(f"{repo}#") and k != own and k not in others]
        if not others:
            return True
        since = self._blocked_since.setdefault(task.key(), time.time())
        if time.time() - since < self.OPEN_PULL_WAIT_SECONDS:
            return False
        logger.warning(f"이슈 #{task.issue_number}: 앞 PR 감시({', '.join(others)})가 오래 끝나지 않아 기다리지 않고 개발을 시작합니다")
        return True

    async def _execute_task(self, task: Task) -> None:
        """작업을 실행"""
        repo = f"{task.repo_owner}/{task.repo_name}"

        try:
            issue = await self._read(self.github.get_issue, repo, task.issue_number)
            # 줄에 서 있는 사이 대표가 종료하거나 보류한 이슈는 손대지 않는다 (라벨을 되돌려 종료 이슈가 되살아났다)
            stopped = issue_is_closed(issue) or await self._held(repo, issue, task.issue_number)
        except Exception as e:
            # 보류·종료했는지 모르는 채 시작하지 않는다
            logger.warning(f"이슈를 확인하지 못해 시작하지 않습니다 (복구 순찰이 다시 시작, 이슈 #{task.issue_number}): {e}")
            return
        if stopped:
            logger.info(f"이슈 #{task.issue_number}: 종료했거나 보류한 이슈라 {task.stage.value} 작업을 건너뜁니다")
            return

        # 프로젝트 계획 이슈는 어느 칸에서 와도 새 프로젝트 진행(설정 → 뼈대 → 문서 → 작업 이슈)을 백그라운드로 이어 간다
        if project_flow.is_plan(issue.get("body")):
            if stage_of(issue) not in ("", "pending"):
                await asyncio.to_thread(self.github.replace_label_group, repo, task.issue_number, "stage/", "stage/pending")
                await self._broadcast_stage(task.issue_number, repo, "pending")
            self.start_project_advance(repo, task.issue_number)
            return

        # 줄에 서 있는 사이 다른 칸으로 옮겼으면 그 칸의 작업이 따로 줄을 섰다
        if stage_of(issue) not in ("", task.stage.value):
            logger.info(f"이슈 #{task.issue_number}: 카드가 {stage_of(issue)}에 있어 {task.stage.value} 작업을 건너뜁니다")
            return

        # 점검 이슈는 착수 전에 다시 점검해, 이미 해결됐거나 API로 고칠 수 있으면 개발 없이 끝낸다
        # (착수·개발 단계에서 다시 시작된 점검 이슈도 같은 처리를 받는다: 모델이 고칠 수 없는 항목을 넘기지 않게)
        if task.stage in (Stage.PENDING, Stage.KICKOFF, Stage.DEVELOPMENT) and await self._handle_inspection_start(task, repo):
            return

        # QA 칸: 열린 에이전트 PR이 있으면 감시를 다시 붙이고, 없으면 병합 뒤 처리나 개발로 보낸다
        if task.stage == Stage.QA:
            await self._resume_qa(task, repo)
            return

        # ROADMAP 작업은 앞 차례가 끝나야 시작한다 (복구 순찰·재시작 등 어느 경로로 와도 코드는 한 번에 하나씩)
        if task.stage in (Stage.KICKOFF, Stage.DEVELOPMENT) and not await self._plan_item_turn_now(repo, task.issue_number):
            logger.info(f"이슈 #{task.issue_number}: 앞 작업이 끝나지 않아 미룹니다")
            return

        # 대기: 차례가 왔으니 착수로 보낸다. ROADMAP 작업은 묻지 않고 바로 개발한다
        # (2026-12-23 대표 결정: ROADMAP·디자인 기준·레퍼런스가 이미 범위와 모양을 정한다)
        if task.stage == Stage.PENDING:
            await self._move_stage(task, repo, "development" if await self._is_plan_item(repo, task.issue_number) else "kickoff")
            return

        # 개발: 착수를 거치지 않고 온 이슈(대표가 카드를 개발로 바로 옮긴 경우 등)는 착수부터 한다
        if task.stage == Stage.DEVELOPMENT and await self._needs_kickoff(repo, task.issue_number):
            logger.info(f"이슈 #{task.issue_number}: 착수를 거치지 않아 착수부터 합니다")
            await self._move_stage(task, repo, "kickoff")
            return

        agent = self.get_agent(task.stage)
        self._current_agent = agent

        if not agent:
            logger.warning(f"{task.stage}에 대한 에이전트를 찾을 수 없습니다.")
            return

        # 이전 단계의 결과 조회 (에이전트 간 데이터 흐름)
        previous_results = self.issue_results.get(self.issue_key(repo, task.issue_number), {})

        await self._notify("agent_started", task, repo)

        # 에이전트 실행 (이전 결과를 컨텍스트로 전달)
        key = self.issue_key(repo, task.issue_number)
        developing = task.stage == Stage.DEVELOPMENT
        cancelled = False
        try:
            waited = developing and self.workspace_lock(repo).locked()
            async with (self.workspace_lock(repo) if developing else nullcontext()):
                # 작업 폴더를 기다리는 사이 카드를 옮겼으면 시작하지 않는다
                if waited and not await self._card_in(repo, task.issue_number, "development"):
                    return
                if developing:
                    # 푸시 전 검사처럼 실행기가 돌지 않는 틈에 온 취소도 기억하게 한다
                    agent_runner.begin(key)
                try:
                    result = await agent.execute({
                        'stage': task.stage.value,
                        'issue_number': task.issue_number,
                        'repo': repo,
                        'previous_results': previous_results
                    })
                finally:
                    if developing:
                        cancelled = agent_runner.is_cancelled(key)
                        agent_runner.end(key)
        except Exception as e:
            # 실패해도 화면이 알 수 있게 알리고, 워커는 계속 돌도록 예외를 다시 던진다
            await self._notify("agent_failed", task, repo, error=redact(str(e)))
            if not cancelled:
                await self._report_failure(task, repo, str(e))
            raise

        # 에이전트가 오류를 돌려줬으면(예: 권한 없음, PR 생성 실패) 이유를 이슈에 남긴다
        if result.get('status') == 'error' and not cancelled:
            await self._report_failure(task, repo, result.get('message', ''))

        # 에이전트가 라벨(단계)을 바꿨을 수 있으므로 대시보드가 다시 읽도록 알린다
        await self._notify("agent_finished", task, repo, status=result.get('status', 'unknown'))

        closed = await self._issue_closed(repo, task.issue_number)
        # 도는 사이 종료한 이슈는 방금 지운 기록을 되살리지 않는다
        if not closed:
            # 결과 저장 (메모리 + SQLite 영구 캐시)
            self.issue_results.setdefault(self.issue_key(repo, task.issue_number), {})[task.stage.value] = result

            # SQLite 캐시에도 저장 (서버 재시작 후에도 유지)
            try:
                self.cache.save(AgentResult(
                    repo=repo,
                    issue_number=task.issue_number,
                    stage=task.stage.value,
                    status=result.get('status', 'unknown'),
                    # 에이전트는 결과를 data에 담는다 (output만 읽으면 늘 빈 값이 저장됐다)
                    output=result.get('output') or result.get('data') or {},
                    duration_ms=result.get('duration_ms', 0)
                ))
            except Exception as e:
                logger.warning(f"캐시 저장 실패 (무시하고 계속): {e}")

        if result.get('status') == 'success':
            logger.info(f"작업 완료: {task.stage}")

        data = result.get('data') or {}
        # 개발자가 착수에서 대표에게 물었다: 답이 올 때까지 이 이슈만 착수 칸에서 기다리고 워커는 다음 일을 한다
        if result.get('status') == 'waiting':
            if await self._card_in(repo, task.issue_number, "kickoff"):
                await self._request_answer(task, repo, data.get('questions') or [])
            return

        # 규칙 문답에 기록할 것이 없었다: PR 없이 문서 이슈를 닫고 다음 문서로 넘어간다
        if result.get('status') == 'success' and data.get('close_onboarding'):
            if await self._card_in(repo, task.issue_number, task.stage.value):
                await asyncio.to_thread(self.github.add_comment, repo, task.issue_number,
                                        f"{QNA_SKIPPED_HEADER}\n\n이어서 다음 프로젝트 문서를 작성할게요.")
                await self._close_onboarding_issue(repo, task.issue_number, issue.get("body"))
            return

        # 개발자가 PR을 올렸으면 단계를 QA로 옮기고 CI·리뷰 반영·병합 감시를 따로 띄운다.
        # 오래 걸리므로 워커를 막지 않고, 병합된 뒤에 종료로 넘긴다
        if task.stage == Stage.DEVELOPMENT and result.get('status') == 'success' and data.get('pr_number'):
            if closed or not await self._card_in(repo, task.issue_number, "development"):
                await self._leave_pull(repo, task.issue_number, data['pr_number'])
                return
            await asyncio.to_thread(self.github.replace_label_group, repo, task.issue_number, "stage/", "stage/qa")
            self._start_delivery(task, repo, data)
            await self._broadcast_stage(task.issue_number, repo, "qa")
            return

        # 단계를 바꾸는 것은 성공한 착수뿐이다: 실패한 뒤 바뀐 라벨은 대표가 옮긴 것이라 여기서 이어 가지 않는다
        if result.get('status') == 'success':
            await self._advance(task, repo, result)

    async def _leave_pull(self, repo: str, issue_number: int, pr_number: int):
        """개발하는 사이 대표가 카드를 옮겼다: 올라온 PR은 두고 감시(병합)하지 않는다. 보류한 이슈에는 PR이 있다고 남긴다"""
        logger.info(f"이슈 #{issue_number}: 개발 중에 카드가 옮겨져 PR #{pr_number}을 감시하지 않습니다")
        try:
            issue = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
            if HOLD_LABEL in (issue.get("labels") or []):
                await asyncio.to_thread(
                    self.github.add_comment, repo, issue_number,
                    f"{HOLD_PREFIX}: 보류하는 사이 개발이 끝나 PR #{pr_number}이 올라와 있어요. 카드를 개발이나 QA로 옮기면 CI 확인과 병합을 시작해요.",
                )
        except Exception as e:
            logger.warning(f"보류한 PR 안내 실패 (무시): {e}")

    def tracked_fixer(self, repo: str, issue_number: int, fixer, card: bool = True):
        """고치는 동안 "고치는 중"으로 표시하고 작업 폴더 잠금을 잡는 수정 함수 (서버 재시작 보호와 현황에 쓴다).
        card=False는 카드가 없는 봇 PR이라 카드 위치를 보지 않는다"""
        key = self.issue_key(repo, issue_number)

        async def run(*args, **kwargs):
            # 다른 이슈의 중요도 높은 개발이 도는 동안은 PR 수정(모델 사용)을 미룬다 (CI 감시는 계속)
            while self.high_priority_developing(repo, issue_number):
                await asyncio.sleep(5)

            async def guarded():
                async with self.workspace_lock(repo):
                    self._fixing.add(key)
                    agent_runner.begin(key)
                    try:
                        # 앞 작업을 기다리는 사이 카드를 옮겼으면 고치지 않는다
                        if card and not await self._card_in(repo, issue_number, "qa"):
                            return False
                        return await fixer(*args, **kwargs)
                    finally:
                        self._fixing.discard(key)
                        agent_runner.end(key)

            inner = asyncio.ensure_future(guarded())
            # 감시가 취소된 뒤 끝난 수정의 오류는 아무도 받지 않으므로 여기서 읽어 둔다
            inner.add_done_callback(log_failure)
            try:
                # 종료로 감시가 취소돼도 실행기 스레드는 멈추지 않고 작업 폴더에 쓴다. 수정은 끝까지 돌게 두고
                # 끝날 때까지 잠금을 쥐고 있어 같은 저장소의 다음 개발이 기다리게 한다
                return await asyncio.shield(inner)
            except asyncio.CancelledError:
                # 아직 잠금을 기다리는 중이면 시작하지 않는다
                if key not in self._fixing:
                    inner.cancel()
                raise

        return run

    async def _report_failure(self, task: Task, repo: str, message: str):
        """단계 실행이 실패한 이유를 이슈 코멘트로 남긴다 (서버 로그를 열어 보지 않아도 알 수 있도록).
        도는 사이 대표가 종료·보류했거나 다른 칸으로 옮겼으면 남기지 않는다"""
        if not await self._card_in(repo, task.issue_number, task.stage.value):
            return
        try:
            await asyncio.to_thread(
                self.github.add_comment, repo, task.issue_number,
                f"## ⚠️ {_STAGE_NAMES.get(task.stage.value, task.stage.value)} 단계를 실행하지 못했어요\n\n{redact(message)[:800]}\n\n원인을 해결한 뒤 상세보기의 **다시 진행** 버튼을 누르면 다시 시도해요."
            )
        except Exception as e:
            logger.warning(f"실패 안내 코멘트 실패 (무시): {e}")

    async def _notify(self, event: str, task: Task, repo: str, **extra):
        """에이전트 진행 상황을 WebSocket으로 알림 (알림 실패가 작업을 막지 않도록 예외는 삼킨다)"""
        try:
            from websocket import manager
            await manager.broadcast({
                "type": event,
                "stage": task.stage.value,
                "issue": task.issue_number,
                "repo": repo,
                **extra
            })
        except Exception as e:
            logger.warning(f"진행 알림 실패 (무시): {e}")

    async def _advance(self, task: Task, repo: str, result: Dict[str, Any]):
        """에이전트가 끝난 뒤 다음으로 넘어간다.

        에이전트가 바꾼 단계 라벨을 읽어, 서버가 실행하는 단계면 이어서 실행한다
        (웹훅이 없어도 대기 → 착수 → 개발 → QA 흐름이 이어지도록).
        """
        try:
            issue = await asyncio.to_thread(self.github.get_issue, repo, task.issue_number)
            current = next((l.split("/", 1)[1] for l in issue.get("labels", []) if l.startswith("stage/")), None)
            if current and current != task.stage.value and current in {s.value for s in Stage}:
                # ROADMAP 작업은 차례가 오기 전에는 착수·개발로 넘어가지 않는다 (코드는 한 번에 하나씩)
                if current in (Stage.KICKOFF.value, Stage.DEVELOPMENT.value) and not await self.is_plan_item_turn(repo, issue.get("body")):
                    logger.info(f"이슈 #{task.issue_number}: 앞 작업이 끝나면 시작합니다")
                    await self._broadcast_stage(task.issue_number, repo, current)
                    return
                await self.process_stage(current, task.issue_number, repo, chained=True)
                await self._broadcast_stage(task.issue_number, repo, current)
        except Exception as e:
            logger.warning(f"다음 단계 진행 실패 (이슈 #{task.issue_number}): {e}")

    def _start_delivery(self, task: Task, repo: str, data: Dict[str, Any]):
        """PR 감시를 백그라운드 작업으로 시작한다 (이슈당 하나)"""
        key = f"{repo}#{task.issue_number}"
        if key in self._deliveries and not self._deliveries[key].done():
            logger.info(f"이미 PR 감시 중입니다: {key}")
            return
        job = asyncio.create_task(self._deliver(task, repo, data))
        self._deliveries[key] = job
        self._delivery_since[key] = time.time()

        def _done(_j, k=key):
            # 대표가 종료해 거둔 뒤 새로 띄운 감시를 지우지 않도록 같은 작업일 때만 뺀다
            if self._deliveries.get(k) is _j:
                self._deliveries.pop(k, None)
                self._delivery_since.pop(k, None)

        job.add_done_callback(_done)
        job.add_done_callback(log_failure)

    async def _issue_closed(self, repo: str, issue_number: int) -> bool:
        """대표가 종료한 이슈인지 다시 읽어 본다 (읽지 못하면 막지 않는다)"""
        try:
            return issue_is_closed(await asyncio.to_thread(self.github.get_issue, repo, issue_number))
        except Exception as e:
            logger.warning(f"이슈 상태 확인 실패 (진행, 이슈 #{issue_number}): {e}")
            return False

    async def _deliver(self, task: Task, repo: str, data: Dict[str, Any]):
        """QA 단계: CI 통과·CodeRabbit 리뷰 반영·병합까지 감시하고, 병합되면 병합 뒤 처리로 넘긴다. 못 넘기면 이유를 남기고 멈춘다"""
        from delivery import DeliveryPipeline, DeliveryResult, StateUnknown

        issue_number = task.issue_number
        agent = self.get_agent(Stage.DEVELOPMENT)

        async def progress(message: str):
            try:
                await asyncio.to_thread(self.github.add_comment, repo, issue_number, f"🔎 **PR 감시**: {message}")
            except Exception as e:
                # 안내를 남기지 못해도 감시는 이어 간다
                logger.warning(f"PR 감시 안내 코멘트 실패 (무시): {e}")
            await self._notify("delivery_update", task, repo, message=message)

        async def is_active() -> bool:
            issue = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
            # 라벨만 보면 닫힌 이슈도 이어 간다: 이슈가 열려 있어야 한다
            return "stage/qa" in issue.get("labels", []) and HOLD_LABEL not in issue["labels"] and not issue_is_closed(issue)

        # 프로젝트 문서 이슈(초기 세팅)의 PR은 CodeRabbit을 기다리지 않고 CI만 보고 병합한다
        # 조회에 실패해도 감시는 기본값(리뷰 기다림, 0회차부터)으로 진행한다
        design_check = None
        try:
            issue = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
            setup = bool(onboarding.step_of(issue.get("body")))
            # 1단계(프로토타입) 작업은 리뷰를 기다리지 않는다 (v3.10.0, 단계 끝 전체 리뷰는 v4.1.4에서 없앴다)
            first_stage = project_flow.item_stage(issue.get("body")) == 1
            use_review = not setup and not first_stage
            # 화면 작업 PR은 병합 전에 레퍼런스와 같은 크기로 찍어 비교한다 (디자인 QA, 2026-12-19 대표 결정)
            # 화면이 없는 저장소(백엔드)는 디자인 QA를 하지 않는다
            # 읽지 못하면 화면이 있는 것으로 보고 이어 간다 (이 블록의 리뷰 설정까지 기본값으로 떨어지지 않게)
            try:
                rules = await asyncio.to_thread(self.github.read_file, repo, "AGENTS.md") if not setup else ""
            except Exception as e:
                logger.warning(f"PR 감시: AGENTS.md를 읽지 못해 화면이 있는 저장소로 봅니다: {e}")
                rules = ""
            if not setup and project_flow.screen_task(issue.get("title", ""), rules or ""):
                design_check = self._design_checker(repo, issue_number, issue.get("title", ""), data["branch"], progress)
        except Exception as e:
            logger.warning(f"PR 감시: 이슈 조회 실패 (리뷰를 기다리는 기본값으로): {e}")
            use_review = True
        start_round = 0
        if data.get("resumed"):
            # 앞서 고친 횟수부터 이어 센다 (서버를 다시 켤 때마다 1회차로 돌아가 끝없이 고치지 않게)
            try:
                start_round = fix_rounds_so_far(await asyncio.to_thread(self.github.get_comments, repo, issue_number), data["pr_number"])
            except Exception as e:
                logger.warning(f"PR 감시: 지난 수정 횟수를 읽지 못했습니다 (0부터): {e}")
            await progress(f"PR #{data['pr_number']} 감시를 이어서 하고 있어요 (서버가 다시 켜졌거나 감시가 멈췄던 PR).")
        else:
            if use_review:
                what = "CodeRabbit 리뷰를 요청하고 CI와 리뷰를 기다리고 있어요"
            elif first_stage:
                what = "CI를 기다리고 있어요(1단계 작업이라 리뷰는 받지 않아요)"
            else:
                what = "CI를 기다리고 있어요(초기 세팅이라 리뷰는 받지 않아요)"
            await progress(f"PR #{data['pr_number']}을 올렸어요. {what}.")
        pipeline = DeliveryPipeline(self.github, self.tracked_fixer(repo, issue_number, agent.fix_pull_request), progress, is_active,
                                    use_review=use_review, design_check=design_check)
        try:
            result = await pipeline.run(repo, issue_number, data["pr_number"], data["branch"], start_round=start_round)
        except StateUnknown as e:
            # 멈춤 라벨을 붙이면 순찰이 건너뛰어 대표가 손으로 이어야 한다: 그대로 두면 GitHub가 돌아온 뒤 순찰이 다시 붙인다
            logger.warning(f"PR 감시를 끝냅니다 (복구 순찰이 이어 감, 이슈 #{issue_number}): {e}")
            return
        except Exception as e:
            result = DeliveryResult(False, f"감시 중 오류가 났어요: {e}")

        if result.aborted:
            return
        if not result.merged:
            # 대표가 이슈를 닫았거나(건너뛰기) 보류·이동했으면 멈춤으로 표시하지 않고 조용히 끝낸다 (닫은 이슈에 멈춤 라벨이 붙었다)
            if not await self._card_in(repo, issue_number, "qa"):
                return
            try:
                await asyncio.to_thread(
                    self.github.add_comment, repo, issue_number,
                    f"## ⚠️ PR 감시를 멈췄어요\n\n{redact(result.message)}\n\nPR을 확인한 뒤 상세보기의 **다시 진행** 버튼을 누르면 PR 감시를 이어 가요(PR을 직접 병합했으면 종료해요). 처음부터 다시 개발하려면 PR을 닫고 카드를 개발로 옮겨 주세요."
                )
            except Exception as e:
                logger.warning(f"QA 중단 코멘트 실패 (무시): {e}")
            mac_notify.notify(f"작업 멈춤: {repo.split('/')[-1]}#{issue_number}", f"PR 감시를 멈췄어요. {result.message}", key=f"stop:{repo}#{issue_number}")
            await self._mark_stopped(repo, issue_number)
            await self._notify("agent_failed", task, repo, error=result.message)
            return

        await self._after_merge(repo, issue_number, result.message, result.merge_sha, getattr(result, "external", False))

    def _design_checker(self, repo: str, issue_number: int, title: str, branch: str, progress):
        """디자인 QA: PR 브랜치의 앱을 레퍼런스와 같은 크기로 찍어 docs/design/reference.json과 비교한다.
        레퍼런스가 없거나 앱을 찍지 못하면 None(막지 않는다). 캡처는 상세 창에서 보게 logs/design-qa/에 남긴다"""
        async def check():
            import os
            import design_ref
            try:
                raw = await asyncio.to_thread(self.github.read_file, repo, design_ref.REFERENCE_JSON)
                ref, target = design_ref.reference_of(raw)
            except Exception as e:
                logger.warning(f"디자인 QA: 레퍼런스 값을 읽지 못했습니다 (건너뜀): {e}")
                ref, target = None, "responsive"
            if not ref:
                return None
            # PR 전 사전 비교를 통과한 커밋 그대로면 다시 찍지 않는다 (최소 기준은 개발자가 맞춰 온다, 2026-12-19 대표 지시)
            try:
                sha = await asyncio.to_thread(self.github.branch_head_sha, repo, branch)
            except Exception:
                sha = ""
            prior = design_ref.passed_before(repo, issue_number, sha)
            if prior:
                await progress(f"디자인 QA {prior[0]}점(기준 {design_ref.PASS_SCORE}점): PR 전 사전 비교를 통과한 커밋 그대로라 다시 찍지 않았어요.")
                return prior
            owner, name = repo.split("/", 1)
            # 작업 폴더를 PR 브랜치로 바꿔 찍으므로 개발·PR 수정과 겹치지 않게 잠근다
            async with self.workspace_lock(repo):
                try:
                    agent = self.get_agent(Stage.DEVELOPMENT)
                    repo_path = await asyncio.to_thread(agent._checkout_for_fix, owner, name, os.getenv("GITHUB_TOKEN", ""), branch)
                    app = await asyncio.to_thread(design_ref.capture_app, repo_path, design_ref.qa_dir(repo, issue_number), target)
                except Exception as e:
                    logger.warning(f"디자인 QA: 앱 화면을 찍지 못했습니다: {e}")
                    app = None
                if app:
                    score, diffs = design_ref.compare(ref, app, home=design_ref.is_home_task(title), top=design_ref.is_top_task(title))
                    # 상세 창에서 레퍼런스|완성을 나란히 보고 점수·차이를 읽게 남긴다
                    await asyncio.to_thread(design_ref.save_result, repo, issue_number, repo_path, score, diffs, sha, target)
            if not app:
                await progress("디자인 QA: 앱 화면을 찍지 못해 이번에는 비교하지 않고 넘어가요.")
                return None
            lines = "\n".join(f"- {d}" for d in diffs) or "- 레퍼런스와 큰 차이가 없어요"
            await progress(f"디자인 QA {score}점(기준 {design_ref.PASS_SCORE}점, 레퍼런스와 같은 방식으로 끝까지 찍어 비교)\n{lines}")
            return score, diffs
        return check

    async def _after_merge(self, repo: str, issue_number: int, merge_message: str, merge_sha: str = "", external: bool = False):
        """PR이 병합된 뒤의 처리: 릴리스 → 배포 완료 코멘트 → 종료 (external: 서버가 병합한 것이 아님)"""
        release_note = await self._release_after_merge(repo)
        try:
            await asyncio.to_thread(self.github.add_comment, repo, issue_number, f"{DEPLOYED_HEADER}\n\n{merge_message}{release_note}")
            issue = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
            await self._finish_after_merge(repo, issue_number, issue.get("body"), merge_sha, external)
        except Exception as e:
            logger.info(f"병합 뒤 다음 단계로 넘기지 못했습니다 (이슈 #{issue_number}, 복구 순찰이 이어서 넘긴다): {e}")

    async def _release_after_merge(self, repo: str) -> str:
        """병합으로 CHANGELOG 버전이 올라갔으면 그 버전의 태그·릴리스를 만든다 (코멘트에 붙일 안내, 없으면 빈 문자열)"""
        try:
            tag = await asyncio.to_thread(self.github.release_from_changelog, repo)
            return f"\n\n릴리스 `{tag}`를 발행했어요." if tag else ""
        except Exception as e:
            logger.warning(f"릴리스를 만들지 못했습니다 (배포는 완료): {e}")
            return ""

    async def _close_onboarding_issue(self, repo: str, issue_number: int, body: Optional[str]):
        """온보딩 이슈는 문서만 만드는 단계라 병합되면 닫고 다음 온보딩(또는 기다리던 첫 이슈)으로 넘어간다"""
        await asyncio.to_thread(self.github.replace_label_group, repo, issue_number, "stage/", "stage/closed")
        await asyncio.to_thread(self.github.set_issue_state, repo, issue_number, "closed")
        self.clear_records(repo, issue_number)
        await self._broadcast_stage(issue_number, repo, "closed")
        await self.finish_onboarding_step(repo, body)

    async def _mark_stopped(self, repo: str, issue_number: int):
        """멈춤 라벨을 붙인다: 카드에 "멈춤"으로 보이고, 대표가 카드를 옮길 때까지 복구 순찰이 다시 시작하지 않는다"""
        try:
            await asyncio.to_thread(self.github.add_label, repo, issue_number, STOPPED_LABEL)
            from websocket import manager
            # 화면이 이슈 목록(라벨)을 다시 읽게 한다
            await manager.broadcast({"type": "agent_finished", "issue": issue_number, "repo": repo, "status": "stopped"})
        except Exception as e:
            logger.warning(f"멈춤 표시 실패 (무시, 이슈 #{issue_number}): {e}")

    async def _stop_for_boss(self, repo: str, issue_number: int, detail: str, stage: str = "qa"):
        """서버가 스스로 넘길 수 없는 이슈: 지금 칸에 둔 채 사유를 남기고 대표에게 알린다 (사람이 확인하는 QA 단계는 없다).
        그 사이 대표가 카드를 옮겼으면 멈춤을 붙이지 않는다"""
        if not await self._card_in(repo, issue_number, stage):
            return
        try:
            await asyncio.to_thread(
                self.github.add_comment, repo, issue_number,
                f"{BOSS_STOP_HEADER}\n\n{detail}\n\n조치한 뒤 카드를 **종료**로 옮기거나, 상세보기의 **다시 진행** 버튼을 눌러 주세요.",
            )
        except Exception as e:
            logger.warning(f"멈춤 사유 코멘트 실패 (무시): {e}")
        mac_notify.notify(f"대표 확인 필요: {repo.split('/')[-1]}#{issue_number}", detail[:200], key=f"stop:{repo}#{issue_number}")
        await self._mark_stopped(repo, issue_number)

    async def _request_answer(self, task: Task, repo: str, questions: List[Dict[str, Any]]):
        """착수 질문을 대표의 답변 대기 목록에 올리고 알린다 (이미 올라 있으면 다시 알리지 않는다)"""
        from approval import get_approval_queue
        from websocket import manager

        queue = get_approval_queue()
        current = queue.get_approval_status(task.issue_number, Stage.KICKOFF.value, repo)
        if current and current.get("status") == "pending":
            return
        queue.request_approval(task.issue_number, Stage.KICKOFF.value, repo)
        await manager.broadcast({"type": "question_updated", "issue": task.issue_number, "repo": repo, "status": "pending"})
        alert = asyncio.create_task(self._notify_question_later(repo, task.issue_number, len(questions)))
        self._question_alerts.add(alert)
        alert.add_done_callback(self._question_alerts.discard)

    async def _notify_question_later(self, repo: str, issue_number: int, count: int):
        """잠시 뒤에도 답을 기다리는 질문만 맥 알림으로 알린다"""
        from approval import get_approval_queue
        await asyncio.sleep(QUESTION_NOTIFY_DELAY)
        status = get_approval_queue().get_approval_status(issue_number, Stage.KICKOFF.value, repo)
        if status and status.get("status") == "pending":
            mac_notify.notify(f"답변 필요: {repo.split('/')[-1]}#{issue_number}",
                              f"개발자가 질문 {count}개를 보냈어요. 대시보드의 착수 질문에서 보기를 골라 주세요.",
                              key=f"question:{repo}#{issue_number}")

    async def _is_plan_item(self, repo: str, issue_number: int) -> bool:
        """ROADMAP에서 자동으로 만든 작업 이슈인지"""
        issue = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
        return bool(project_flow.item_of((issue or {}).get("body")))

    async def _needs_kickoff(self, repo: str, issue_number: int) -> bool:
        """개발 칸에 온 이슈가 착수를 거치지 않았는지: 착수 기록(옛 이슈는 기획서)이 없고 열린 에이전트 PR도 없는 일반 이슈 (읽지 못하면 막지 않는다)"""
        try:
            # ROADMAP 작업은 착수를 거치지 않는다
            if await self._is_plan_item(repo, issue_number):
                return False
            comments = await asyncio.to_thread(self.github.get_comments, repo, issue_number)
            if any((c.get("body") or "").startswith((KICKOFF_STARTED, LEGACY_KICKOFF_STARTED, PLAN_HEADER)) for c in comments):
                return False
            return not await asyncio.to_thread(self.github.open_agent_pull, repo, issue_number)
        except Exception as e:
            logger.warning(f"착수 기록 확인 실패 (개발로 진행): {e}")
            return False

    async def create_onboarding_issue(self, repo: str, step: int, parent: int = 0) -> Dict[str, Any]:
        """온보딩 n번 이슈를 만들고 착수부터 시작한다 (1번은 개발자가 규칙을 묻고, 2·3번은 틀이 정해져 있어 질문 없이 개발로 넘어간다)"""
        from websocket import manager

        spec = onboarding.issue_spec(step, parent)
        stage = "kickoff"
        issue = await asyncio.to_thread(
            self.github.create_issue, repo, spec["title"], spec["body"], ["priority/보통", f"stage/{stage}"]
        )
        await manager.broadcast({"type": "issue_created", "repo": repo, "number": issue.get("number")})
        asyncio.create_task(self.process_stage(stage, issue.get("number"), repo))
        logger.info("온보딩 이슈 생성", repo=repo, step=step, number=issue.get("number"), parent=parent)
        return issue

    async def finish_onboarding_step(self, repo: str, body: Optional[str]):
        """끝난 온보딩 이슈의 다음 차례: 다음 온보딩 이슈를 만들고, 마지막이면 기다리던 첫 이슈를 시작한다"""
        parent = onboarding.parent_of(body)
        following = onboarding.next_step(body)
        # 새 프로젝트 흐름은 기본 문서(3단계)를 서버가 이미 만들었으므로 ROADMAP(2단계)이 마지막이다
        last = onboarding.step_of(body) == onboarding.LAST_STEP
        if following == onboarding.LAST_STEP and parent and await self._is_project_plan(repo, parent):
            following, last = 0, True
        if following:
            await self.create_onboarding_issue(repo, following, parent)
            return
        if last and parent:
            try:
                first = await asyncio.to_thread(self.github.get_issue, repo, parent)
            except Exception as e:
                logger.warning(f"온보딩을 기다리던 이슈 확인 실패 (진행): {e}")
                first = {}
            # 기다리지 않고 대표가 먼저 시작했거나 종료한 이슈는 대기로 되돌리지 않는다
            if issue_is_closed(first) or (not project_flow.is_plan(first.get("body")) and stage_of(first) not in ("", "pending")):
                return
            try:
                await asyncio.to_thread(
                    self.github.add_comment, repo, parent,
                    "## ▶️ 프로젝트 문서를 준비했어요\n\n규칙 문답, 전체 작업 계획(ROADMAP), 기본 문서가 준비되어 이 이슈를 이어서 진행하고 있어요."
                )
            except Exception as e:
                logger.warning(f"온보딩 완료 코멘트 실패 (무시): {e}")
            await self.process_stage("pending", parent, repo)

    async def _broadcast_stage(self, issue_number: int, repo: str, new_stage: str):
        """단계가 바뀐 것을 화면에 알린다"""
        from websocket import manager
        # 종료했거나 대기로 돌아간 이슈는 등록 순번을 지운다 (다시 줄을 서면 맨 뒤부터)
        if new_stage in ("closed", "pending"):
            self._issue_seq.pop(self.issue_key(repo, issue_number), None)
        await manager.broadcast({
            "type": "issue_updated",
            "issue_id": issue_number,
            "repo": repo,
            "new_stage": new_stage
        })

    async def _plan_item_turn_now(self, repo: str, issue_number: int) -> bool:
        """작업 이슈가 지금 차례인지 (작업 이슈가 아니면 True). 읽지 못하면 앞 차례가 열려 있을 수 있어 미룬다"""
        try:
            issue = await self._read(self.github.get_issue, repo, issue_number)
            return await self.is_plan_item_turn(repo, issue.get("body"))
        except Exception as e:
            logger.warning(f"작업 차례를 확인하지 못해 미룹니다 (복구 순찰이 다시 시작): {e}")
            return False

    async def _move_stage(self, task: Task, repo: str, stage: str):
        """단계 라벨을 옮기고 그 단계를 이어서 실행한다 (서버가 옮기는 것이라 연쇄 횟수를 센다)"""
        await asyncio.to_thread(self.github.replace_label_group, repo, task.issue_number, "stage/", f"stage/{stage}")
        # 줄을 세운 뒤 알린다 (화면이 현황을 다시 읽을 때 줄에 보이게)
        await self.process_stage(stage, task.issue_number, repo, chained=True)
        await self._broadcast_stage(task.issue_number, repo, stage)

    async def _resume_qa(self, task: Task, repo: str):
        """QA 칸의 이슈: 열린 에이전트 PR이 있으면 감시를 다시 붙이고, 병합까지 끝났으면 병합 뒤 처리를, 둘 다 아니면 개발로 되돌린다"""
        pr = await asyncio.to_thread(self.github.open_agent_pull, repo, task.issue_number)
        if pr:
            self._start_delivery(task, repo, {"pr_number": pr["number"], "branch": pr["branch"], "resumed": True})
            return
        if not await self._resume_after_merge(repo, task.issue_number):
            await self._move_stage(task, repo, "development")

    async def _resume_after_merge(self, repo: str, issue_number: int, developing: bool = False) -> bool:
        """열린 PR이 없는 이슈의 최근 회차가 실제로 병합됐으면 병합 뒤 처리를 시작한다 (시작했으면 True).
        배포 코멘트가 없으면(병합 직후 서버가 꺼졌거나 사람이 직접 병합) 릴리스·배포 코멘트부터 한다"""
        pull = await asyncio.to_thread(self.github.last_agent_pull, repo, issue_number)
        comments = await asyncio.to_thread(self.github.get_comments, repo, issue_number)
        if not merged_round(comments, pull, developing):
            return False
        issue = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
        opened = moment(pull.get("created_at")) if pull else None
        if stage_of(issue) != "qa":
            # 병합 뒤 처리는 QA 칸에서 한다 (멈추더라도 QA 칸에 남게)
            await asyncio.to_thread(self.github.replace_label_group, repo, issue_number, "stage/", "stage/qa")
            await self._broadcast_stage(issue_number, repo, "qa")
        # 지난 회차의 배포 코멘트는 이번 PR의 것이 아니다
        deployed = [c for c in comments if has_header(c.get("body") or "", DEPLOYED_HEADER)
                    and not (opened and (at := moment(c.get("created_at"))) and at < opened)]
        self._start_after_merge(repo, issue_number, issue.get("body"), (pull or {}).get("merge_sha") or "",
                                external=not deployed or "이미 병합" in deployed[-1]["body"], deployed=bool(deployed))
        return True

    async def _is_project_plan(self, repo: str, issue_number: int) -> bool:
        try:
            issue = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
        except Exception:
            return False
        return project_flow.is_plan(issue.get("body"))

    def get_agent(self, stage: Stage):
        """단계에 해당하는 에이전트 반환 (착수·개발 모두 개발자. 대기는 서버가 착수로 보내고, QA는 서버의 PR 감시)"""
        if stage == Stage.KICKOFF:
            from agents.kickoff_agent import KickoffAgent
            return KickoffAgent(self.llm, self.github)
        if stage == Stage.DEVELOPMENT:
            from agents.development import DevelopmentAgent
            return DevelopmentAgent(self.llm, self.github)
        return None

    async def process_stage(self, stage: str, issue_number: int, repo: str, chained: bool = False):
        """단계 처리 (메인 API·연쇄 실행에서 호출)

        이슈별 잠금과 중복 제거를 통해 동일 작업의 동시 실행을 방지한다.
        chained=True는 에이전트가 단계를 넘겨 이어지는 실행이며, 같은 단계를 너무 여러 번 돌면 멈춘다.
        """
        legacy = stage in LEGACY_STAGES
        stage = LEGACY_STAGES.get(stage, stage)
        owner, name = repo.split("/", 1)
        task = Task(stage=Stage(stage), issue_number=issue_number, repo_owner=owner, repo_name=name)
        issue_key, task_key = self.issue_key(repo, issue_number), task.key()

        # 사용자가 직접 옮긴 경우는 그 이슈의 연쇄 횟수를 지운다
        if not chained:
            for k in [k for k in self._chain_counts if k.startswith(f"{issue_key}:")]:
                del self._chain_counts[k]
        if task_key in self._queued_tasks:
            logger.info(f"중복 작업 감지, 건너뜀: {task_key}")
            return
        # GitHub를 읽는 동안 같은 작업이 또 들어오지 않고, 화면에도 바로 줄 선 것으로 보이게 먼저 표시한다
        self._queued_tasks.add(task_key)
        try:
            queued = await self._enqueue(task, repo, legacy, chained)
        except BaseException:
            self._queued_tasks.discard(task_key)
            raise
        if not queued:
            self._queued_tasks.discard(task_key)

    async def _enqueue(self, task: Task, repo: str, legacy: bool, chained: bool) -> bool:
        """작업을 줄에 세운다 (같은 단계를 너무 여러 번 돌았으면 멈추고 False)"""
        stage, issue_number = task.stage.value, task.issue_number
        issue_key = self.issue_key(repo, issue_number)
        if chained:
            count_key = f"{issue_key}:{stage}"
            self._chain_counts[count_key] = self._chain_counts.get(count_key, 0) + 1
            if self._chain_counts[count_key] > MAX_CHAIN_PER_STAGE:
                logger.warning(f"{issue_key}의 {stage} 단계가 연쇄로 {MAX_CHAIN_PER_STAGE}회를 넘어 중단합니다.")
                try:
                    await asyncio.to_thread(
                        self.github.add_comment, repo, issue_number,
                        f"⚠️ {_STAGE_NAMES[stage]} 단계가 자동으로 {MAX_CHAIN_PER_STAGE}회 반복돼 멈췄어요. 내용을 확인한 뒤 직접 단계를 옮겨 주세요."
                    )
                except Exception as e:
                    logger.warning(f"중단 안내 코멘트 실패 (무시): {e}")
                await self._mark_stopped(repo, issue_number)
                return False

        # 이슈마다 순번 하나: 단계가 바뀌어도 처음 줄 선 순서를 지킨다. GitHub를 읽기 전에 정해 먼저 부른 이슈가 앞선다
        task.seq = self._issue_seq.setdefault(issue_key, self.task_queue.next_seq())
        # 없앤 단계 라벨(LEGACY_STAGES)이 남은 이슈는 지금 단계로 옮겨 이어 간다
        if legacy:
            try:
                await asyncio.to_thread(self.github.replace_label_group, repo, issue_number, "stage/", f"stage/{stage}")
                await self._broadcast_stage(issue_number, repo, stage)
            except Exception as e:
                logger.warning(f"옛 단계 라벨을 옮기지 못했습니다 (이슈 #{issue_number}, 그대로 진행): {e}")
        task.priority = _QA_TURN if stage == "qa" else await self._priority_of(repo, issue_number)
        await self.task_queue.put(task)
        logger.info(f"{stage} 단계 작업이 큐에 추가되었습니다. 이슈 번호: #{issue_number}")
        return True

    async def _priority_of(self, repo: str, issue_number: int) -> int:
        """이슈의 지금 중요도 차례 값 (라벨을 읽지 못하면 보통)"""
        try:
            issue = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
        except Exception as e:
            logger.warning(f"중요도를 읽지 못했습니다 (보통으로, 이슈 #{issue_number}): {e}")
            return PRIORITY_ORDER["보통"]
        label = next((l.split("/", 1)[1] for l in issue.get("labels", []) if l.startswith("priority/")), "보통")
        return PRIORITY_ORDER.get(label, PRIORITY_ORDER["보통"])

    def reprioritize(self, repo: str, issue_number: int, priority: str):
        """대시보드에서 중요도를 바꾸면 줄 서 있는 작업의 차례도 바꾼다 (지금 하는 개발은 멈추지 않는다)"""
        value = PRIORITY_ORDER.get(priority, PRIORITY_ORDER["보통"])
        self.task_queue.reprioritize(repo, issue_number, value)

    def high_priority_developing(self, repo: str = "", issue_number: int = 0) -> bool:
        """다른 이슈의 중요도 높은 개발이 진행 중인지 (그동안 PR 수정은 미룬다)"""
        current = self._current
        return bool(current and current["stage"] == Stage.DEVELOPMENT.value and current.get("priority") == _HIGH
                    and not (current["repo"] == repo and current["issue"] == issue_number))

    def get_stage_agent(self, stage: Stage) -> str:
        """단계별 담당 이름 반환"""
        agent_map = {
            Stage.PENDING: "queue",
            Stage.KICKOFF: "kickoff-agent",
            Stage.DEVELOPMENT: "development-agent",
            Stage.QA: "delivery",
        }
        return agent_map.get(stage, "unknown-agent")


# 전역 인스턴스
orchestrator = Orchestrator()
