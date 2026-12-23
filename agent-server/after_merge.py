"""
병합 뒤 처리와 사람 없이 끝내는 일: 병합 뒤 종료, 점검 이슈 사전 처리, CI가 실패한 봇 PR 수정 (Orchestrator가 물려받는다)
"""

import asyncio
import time
from typing import Optional

import durations
import inspection_fix
import onboarding
import mac_notify
from logger import get_logger
from redact import redact
from task_types import (
    has_header,
    BOT_FIX_PREFIX, BOT_FIX_STOPPED_HEADER, MERGED_HEADER, Stage, Task, log_failure,
)

logger = get_logger("orchestrator")


class AfterMergeMixin:
    """병합 뒤 처리 (self.github, self._stop_for_boss 등 Orchestrator의 속성을 쓴다)"""

    async def fix_bot_pull(self, repo: str, pr_number: int, branch: str, reason: str = "ci") -> bool:
        """CI가 실패한 봇 PR(Dependabot 등)을 개발 에이전트가 고치고 CI 통과 뒤 병합하게 한다 (시작했으면 True)

        이슈가 없으므로 PR 번호를 이슈 번호로 쓴다 (GitHub에서 PR도 이슈라 코멘트·본문을 그대로 읽고 쓴다).
        봇 PR 수정은 한 번에 하나만 돌리고, 한 번 중단된 PR은 다시 고치지 않는다.
        """
        if any(k.startswith(BOT_FIX_PREFIX) and not job.done() for k, job in self._deliveries.items()):
            return False
        key = f"{BOT_FIX_PREFIX}{repo}#{pr_number}"
        comments = await asyncio.to_thread(self.github.get_comments, repo, pr_number)
        if any(has_header(c.get("body") or "", BOT_FIX_STOPPED_HEADER) for c in comments):
            return False
        job = asyncio.create_task(self._fix_bot_pull(repo, pr_number, branch, reason))
        self._deliveries[key] = job
        job.add_done_callback(lambda _j: self._deliveries.pop(key, None))
        job.add_done_callback(log_failure)
        return True

    async def _fix_bot_pull(self, repo: str, pr_number: int, branch: str, reason: str = "ci"):
        from delivery import DeliveryPipeline, DeliveryResult

        async def progress(message: str):
            await asyncio.to_thread(self.github.add_comment, repo, pr_number, f"🤖 **봇 PR 자동 수정**: {message}")

        # 원인에 맞게 안내한다 (충돌이면 먼저 기본 브랜치를 합쳐 넣고, 그 뒤 CI가 실패하면 개발 에이전트가 고친다)
        if reason == "conflict":
            await progress("기본 브랜치와 충돌해 CI가 돌지 않아요. 기본 브랜치를 합쳐 넣고, CI가 실패하면 개발 에이전트가 고쳐요. CI가 통과하면 병합할게요.")
        else:
            await progress("CI가 실패해 개발 에이전트가 고쳐요. CI가 통과하면 병합할게요.")
        agent = self.get_agent(Stage.DEVELOPMENT)
        try:
            # 봇이 올린 PR은 CodeRabbit이 리뷰하지 않으므로 리뷰를 요청하지 않고 CI만 본다
            result = await DeliveryPipeline(self.github, self.tracked_fixer(repo, pr_number, agent.fix_pull_request, card=False), progress, None,
                                            use_review=False).run(repo, pr_number, pr_number, branch)
        except Exception as e:
            result = DeliveryResult(False, f"수정 중 오류가 났어요: {e}")
        if result.merged:
            logger.info(f"봇 PR 자동 수정 뒤 병합: {repo}#{pr_number}")
            return
        await asyncio.to_thread(
            self.github.add_comment, repo, pr_number,
            f"{BOT_FIX_STOPPED_HEADER}\n\n{redact(result.message)}\n\n자동으로 다시 고치지 않아요. 업그레이드를 계획해서 직접 진행하거나 PR을 닫아 주세요.",
        )
        mac_notify.notify(f"작업 멈춤: {repo.split('/')[-1]} 봇 PR #{pr_number}", result.message, key=f"bot:{repo}#{pr_number}")

    def _start_after_merge(self, repo: str, issue_number: int, body: Optional[str], merge_sha: str = "",
                           external: bool = False, deployed: bool = True):
        """병합 뒤 처리를 백그라운드로 시작한다 (PR 감시와 같은 목록에 올려 순찰·현황이 작업 중으로 본다).
        external: 서버가 병합했는지 알 수 없음, deployed: 릴리스와 배포 코멘트까지 끝났음"""
        key = self.issue_key(repo, issue_number)
        work = self._finish_after_merge(repo, issue_number, body, merge_sha, external) if deployed \
            else self._after_merge(repo, issue_number, "PR이 이미 병합되어 있어요.", merge_sha, external)
        job = asyncio.create_task(work)
        self._deliveries[key] = job
        self._delivery_since[key] = time.time()

        def _done(_j, k=key):
            # 대표가 종료해 거둔 뒤 새로 띄운 작업을 지우지 않도록 같은 작업일 때만 뺀다
            if self._deliveries.get(k) is _j:
                self._deliveries.pop(k, None)
                self._delivery_since.pop(k, None)

        job.add_done_callback(_done)
        # 예외가 묻히지 않게 로그로 남긴다
        job.add_done_callback(log_failure)

    async def _finish_after_merge(self, repo: str, issue_number: int, body: Optional[str], merge_sha: str = "", external: bool = False):
        """병합이 끝난 이슈를 마무리한다: 온보딩이면 닫고 다음 차례, 점검 이슈는 해결이 확인되면 닫고, 그 밖에는 바로 종료한다"""
        if onboarding.step_of(body):
            await self._close_onboarding_issue(repo, issue_number, body)
            return
        key = inspection_fix.marker_key(body)
        if key:
            try:
                resolved = not await inspection_fix.still_present(self.github, repo, key, sha=merge_sha)
            except Exception as e:
                logger.warning(f"병합 뒤 재점검 실패 (대표에게 알림): {e}")
                resolved = False
            # 병합 커밋의 CI를 기다리는 사이 대표가 카드를 옮겼으면 닫지도 멈추지도 않는다
            if not await self._card_in(repo, issue_number, "qa"):
                return
            if resolved:
                await self._close_resolved(repo, issue_number, "병합 뒤 다시 점검해 이 항목이 해결된 것을 확인했어요.")
                return
            # 고쳤는데도 항목이 남았으면 중요도와 관계없이 대표가 본다
            await self._stop_for_boss(repo, issue_number, "PR을 병합했지만 다시 점검해 보니 이 점검 항목이 아직 남아 있어요.")
            return
        # QA 칸에서 CI·리뷰·디자인 QA를 모두 통과해 병합했으니 바로 종료한다 (2026-12-23 대표 결정: 병합 뒤 기본 브랜치 CI 확인은 없앴다)
        note = "PR이 병합되어 있어 종료했어요." if external else "QA를 통과해 PR을 병합했어요."
        await self._close_without_qa(repo, issue_number, MERGED_HEADER, note)

    async def _handle_inspection_start(self, task: Task, repo: str) -> bool:
        """점검 이슈의 착수 전 처리 (처리를 끝냈으면 True, 평소처럼 착수·개발로 보낼 것이면 False)"""
        try:
            issue = await asyncio.to_thread(self.github.get_issue, repo, task.issue_number)
        except Exception as e:
            # 이슈를 못 읽으면 판단하지 않고 평소처럼 진행한다
            logger.warning(f"점검 이슈 확인 실패 (그대로 진행): {e}")
            return False
        key = inspection_fix.marker_key(issue.get("body"))
        if not key:
            return False
        outcome, note = await inspection_fix.handle_start(self.github, repo, key)
        if outcome == inspection_fix.RESOLVED:
            await self._close_resolved(repo, task.issue_number, note)
            return True
        if outcome == inspection_fix.HANDED_OFF:
            await self._close_without_qa(repo, task.issue_number, inspection_fix.HANDED_OFF_HEADER, note)
            return True
        if outcome == inspection_fix.MANUAL:
            # 사람만 할 수 있는 항목: 멈추고 대표에게 알린다 (조치한 뒤 대표가 카드를 종료로 옮긴다)
            await self._stop_for_boss(repo, task.issue_number, note, stage=task.stage.value)
            return True
        return False

    async def _close_resolved(self, repo: str, issue_number: int, note: str):
        """해결이 확인된 점검 이슈를 닫는다"""
        await self._close_without_qa(repo, issue_number, inspection_fix.RESOLVED_HEADER, note)

    async def _close_without_qa(self, repo: str, issue_number: int, header: str, note: str):
        """사유와 소요 시간을 코멘트로 남기고 종료한다 (ROADMAP 작업 이슈면 같은 계획의 다음 차례를 시작한다)"""
        # 코멘트만 남기고 끊겼다가 다시 온 이슈에는 같은 종료 코멘트를 또 달지 않는다
        if not await self._last_comment_is(repo, issue_number, header):
            await asyncio.to_thread(self.github.add_comment, repo, issue_number, f"{header}\n\n{note}{await self._duration_note(repo, issue_number)}")
        await asyncio.to_thread(self.github.replace_label_group, repo, issue_number, "stage/", "stage/closed")
        await asyncio.to_thread(self.github.set_issue_state, repo, issue_number, "closed")
        self.clear_records(repo, issue_number)
        await self._broadcast_stage(issue_number, repo, "closed")
        try:
            closed = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
            await self.start_next_plan_item(repo, closed.get("body"))
        except Exception as e:
            logger.warning(f"다음 작업 시작 실패 (복구 순찰이 이어서 시작): {e}")

    async def _last_comment_is(self, repo: str, issue_number: int, header: str) -> bool:
        try:
            comments = await asyncio.to_thread(self.github.get_comments, repo, issue_number)
            return bool(comments) and has_header(comments[-1].get("body") or "", header)
        except Exception as e:
            logger.warning(f"종료 코멘트 확인 실패 (새로 남김): {e}")
            return False

    async def _duration_note(self, repo: str, issue_number: int) -> str:
        """종료 코멘트에 붙일 소요 시간 기록 (읽지 못하면 빈 문자열: 종료를 막지 않는다)"""
        try:
            from datetime import datetime, timezone
            issue = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
            comments = await asyncio.to_thread(self.github.get_comments, repo, issue_number)
            line = durations.summary(durations.timeline(issue.get("created_at"), datetime.now(timezone.utc).isoformat(), comments))
            return f"\n\n{durations.RECORD_PREFIX} {line}" if line else ""
        except Exception as e:
            logger.warning(f"소요 시간 기록 실패 (무시): {e}")
            return ""
