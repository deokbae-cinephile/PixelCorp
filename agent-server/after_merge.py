"""
병합 뒤 처리와 사람 없이 끝내는 일: 자동 종료·자동 QA, 점검 이슈 사전 처리, CI가 실패한 봇 PR 수정 (Orchestrator가 물려받는다)
"""

import asyncio
import time
from typing import Optional

import auto_qa
import durations
import inspection_fix
import onboarding
import mac_notify
from logger import get_logger
from task_types import (
    has_header,
    AUTO_QA_STARTED, BOT_FIX_PREFIX, BOT_FIX_STOPPED_HEADER, Stage, Task, log_failure,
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
            result = await DeliveryPipeline(self.github, self.tracked_fixer(repo, pr_number, agent.fix_pull_request), progress, None,
                                            use_review=False).run(repo, pr_number, pr_number, branch)
        except Exception as e:
            result = DeliveryResult(False, f"수정 중 오류가 났어요: {e}")
        if result.merged:
            logger.info(f"봇 PR 자동 수정 뒤 병합: {repo}#{pr_number}")
            return
        await asyncio.to_thread(
            self.github.add_comment, repo, pr_number,
            f"{BOT_FIX_STOPPED_HEADER}\n\n{result.message}\n\n자동으로 다시 고치지 않아요. 업그레이드를 계획해서 직접 진행하거나 PR을 닫아 주세요.",
        )
        mac_notify.notify(f"작업 멈춤: {repo.split('/')[-1]} 봇 PR #{pr_number}", result.message, key=f"bot:{repo}#{pr_number}")

    def _start_after_merge(self, repo: str, issue_number: int, body: Optional[str]):
        """병합 뒤 처리를 백그라운드로 시작한다 (PR 감시와 같은 목록에 올려 순찰·비서가 작업 중으로 본다)"""
        key = self.issue_key(repo, issue_number)
        job = asyncio.create_task(self._finish_after_merge(repo, issue_number, body))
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

    async def _finish_after_merge(self, repo: str, issue_number: int, body: Optional[str], merge_sha: str = ""):
        """병합이 끝난 이슈를 마무리한다: 온보딩이면 닫고 다음 차례, 점검 이슈는 해결이 확인되면 닫고, 중요도 높음은 자동 QA를 거친다"""
        if onboarding.step_of(body):
            await self._close_onboarding_issue(repo, issue_number, body)
            return
        key = inspection_fix.marker_key(body)
        if key:
            try:
                resolved = not await inspection_fix.still_present(self.github, repo, key)
            except Exception as e:
                logger.warning(f"병합 뒤 재점검 실패 (대표에게 알림): {e}")
                resolved = False
            if resolved:
                await self._close_resolved(repo, issue_number, "병합 뒤 다시 점검해 이 항목이 해결된 것을 확인했어요.")
                return
            # 고쳤는데도 항목이 남았으면 중요도와 관계없이 대표가 본다
            await self._stop_for_boss(repo, issue_number, "PR을 병합했지만 다시 점검해 보니 이 점검 항목이 아직 남아 있어요.")
            return
        # 중요도와 관계없이 자동 QA(병합 뒤 기본 브랜치 CI)로 확인한다. 보통 이슈를 병합으로 바로 끝내 main CI 실패를 놓치고
        # 다음 PR이 그 실패를 떠안았다 (wavve-copy #14 → #15, 2026-12-19 대표 결정. 그 전에는 높음만 확인).
        await self._run_auto_qa(repo, issue_number, merge_sha)

    async def _run_auto_qa(self, repo: str, issue_number: int, merge_sha: str = ""):
        """자동 QA: 통과면 종료, 실패면 개발자가 고쳐 새 PR(한도 넘으면 대표에게), 판단할 수 없으면 멈추고 대표에게"""
        # 도는 동안 대시보드가 PR 감시(CI 대기)와 구분해 "병합 결과를 확인하는 중"으로 보인다
        key = self.issue_key(repo, issue_number)
        self._verifying.add(key)
        try:
            await self._auto_qa_steps(repo, issue_number, merge_sha)
        finally:
            self._verifying.discard(key)

    async def _auto_qa_steps(self, repo: str, issue_number: int, merge_sha: str = ""):
        await asyncio.to_thread(self.github.add_comment, repo, issue_number, f"{AUTO_QA_STARTED}: 병합된 기본 브랜치의 CI를 확인하고 있어요.")
        try:
            # 확인 시점의 기본 브랜치 최신 커밋이 아니라 이 PR의 병합 커밋을 본다 (모르면 최신 커밋)
            passed, detail = await auto_qa.verify(self.github, repo, sha=merge_sha)
        except Exception as e:
            passed, detail = None, f"자동 QA를 하지 못했어요: {e}"
        # 확인하는 사이 대표가 종료했으면 대기로 되돌리거나 멈춤으로 표시하지 않는다 (종료한 이슈를 되살리지 않게)
        if not passed and await self._issue_closed(repo, issue_number):
            logger.info(f"이슈 #{issue_number}: 자동 QA 중에 종료되어 재작업하지 않습니다")
            return
        if passed:
            await self._close_without_qa(repo, issue_number, auto_qa.PASSED_HEADER, detail)
            return
        if passed is False:
            comments = await asyncio.to_thread(self.github.get_comments, repo, issue_number)
            if auto_qa.rework_count(comments) < auto_qa.MAX_REWORKS:
                # 기획부터 다시 하지 않고 실패 내용으로 개발자가 고치기만 한다 (2026-12-22 대표 결정). FAILED_NOTE는 한도를 세는 표식
                await asyncio.to_thread(
                    self.github.add_comment, repo, issue_number,
                    f"## 🔧 {auto_qa.FAILED_NOTE}\n\n개발자가 실패 내용으로 고쳐 새 PR을 올릴게요.\n{detail}",
                )
                # 확인은 끝났다: 고치고 감시하는 동안은 "병합 결과 확인"이 아니라 PR 수정·CI 대기로 보이게 한다
                self._verifying.discard(self.issue_key(repo, issue_number))
                await self._fix_after_qa(repo, issue_number, detail)
                return
            detail = f"자동 QA 실패로 {auto_qa.MAX_REWORKS}번 재작업했지만 기본 브랜치 CI가 여전히 실패해요.\n{detail}"
        # 시간 초과·반복 실패: 멈추고 대표가 본다
        await self._stop_for_boss(repo, issue_number, detail)

    async def _fix_after_qa(self, repo: str, issue_number: int, detail: str):
        """자동 QA 실패를 개발자가 기본 브랜치에서 새 브랜치로 고쳐 PR을 올리고, 그 PR을 평소처럼 감시한다 (못 고치면 대표에게)"""
        agent = self.get_agent(Stage.DEVELOPMENT)
        # 고치는 동안 현황에 "PR 수정"으로 보이게 한다
        result = await self.tracked_fixer(repo, issue_number, agent.fix_main_ci)(repo, issue_number, [detail])
        data = result.get("data") or {}
        if result.get("status") != "success" or not data.get("pr_number"):
            await self._stop_for_boss(repo, issue_number, result.get("message") or "자동 QA 실패를 고치지 못했어요.")
            return
        # 고치는 사이 대표가 종료했으면 PR을 감시(병합)하지 않는다
        if await self._issue_closed(repo, issue_number):
            logger.info(f"이슈 #{issue_number}: 자동 QA 수정 중에 종료되어 PR #{data['pr_number']}을 감시하지 않습니다")
            return
        await asyncio.to_thread(self.github.replace_label_group, repo, issue_number, "stage/", "stage/qa")
        await self._broadcast_stage(issue_number, repo, "qa")
        owner, name = repo.split("/", 1)
        # 지금 이 작업이 이슈의 감시 자리를 차지하고 있어 새로 띄우지 않고 이어서 감시한다 (병합되면 다시 자동 QA)
        await self._deliver(Task(stage=Stage.DEVELOPMENT, issue_number=issue_number, repo_owner=owner, repo_name=name), repo, data)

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
            await self._stop_for_boss(repo, task.issue_number, note)
            return True
        return False

    async def _close_resolved(self, repo: str, issue_number: int, note: str):
        """해결이 확인된 점검 이슈를 닫는다"""
        await self._close_without_qa(repo, issue_number, inspection_fix.RESOLVED_HEADER, note)

    async def _close_without_qa(self, repo: str, issue_number: int, header: str, note: str):
        """사유와 소요 시간을 코멘트로 남기고 종료한다 (ROADMAP 작업 이슈면 같은 계획의 다음 차례를 시작한다)"""
        await asyncio.to_thread(self.github.add_comment, repo, issue_number, f"{header}\n\n{note}{await self._duration_note(repo, issue_number)}")
        await asyncio.to_thread(self.github.replace_label_group, repo, issue_number, "stage/", "stage/closed")
        await asyncio.to_thread(self.github.set_issue_state, repo, issue_number, "closed")
        await self._broadcast_stage(issue_number, repo, "closed")
        try:
            closed = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
            await self.start_next_plan_item(repo, closed.get("body"))
        except Exception as e:
            logger.warning(f"다음 작업 시작 실패 (복구 순찰이 이어서 시작): {e}")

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
