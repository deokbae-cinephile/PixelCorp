"""
복구 순찰: 서버 재시작·장애로 끊긴 작업을 찾아 사람이 칸을 옮기지 않아도 다시 시작한다 (Orchestrator가 물려받는다)
"""

import asyncio
from typing import Any, Dict, List

import onboarding
import project_flow
import mac_notify
from logger import get_logger
from task_types import (
    has_header,
    AUTO_QA_STARTED, DEPLOYED_HEADER, HOLD_NOTE, LEGACY_STAGES, MAX_RECOVERY_ATTEMPTS, RECOVERY_GIVE_UP_HEADER,
    RECOVERY_INTERVAL_SECONDS, RECOVERY_START_DELAY_SECONDS, STOPPED_LABEL, Stage, Task,
)

logger = get_logger("orchestrator")


class RecoveryMixin:
    """복구 순찰 (self.github, self.process_stage, self._deliveries 등 Orchestrator의 속성을 쓴다)"""

    async def _recovery_loop(self):
        """서버가 켜진 뒤 잠시 기다렸다가, 이후 주기마다 복구 순찰을 돈다"""
        await asyncio.sleep(RECOVERY_START_DELAY_SECONDS)
        while self.running:
            try:
                from common import all_repos
                await self.recover(all_repos())
            except Exception as e:
                logger.warning(f"복구 순찰 실패 (다음 주기에 다시): {e}")
            await asyncio.sleep(RECOVERY_INTERVAL_SECONDS)

    def _is_active(self, repo: str, issue_number: int) -> bool:
        """이 이슈에 실행 중·대기 중·PR 감시 중인 일이 있는지"""
        key = self.issue_key(repo, issue_number)
        cur = self._current
        if cur and cur["repo"] == repo and cur["issue"] == issue_number:
            return True
        if key in self._deliveries and not self._deliveries[key].done():
            return True
        return any(k.startswith(f"{repo}:") and k.endswith(f":{issue_number}") for k in self._queued_tasks)

    async def recover(self, repos: List[str]) -> List[str]:
        """끊긴 작업을 찾아 다시 시작한다 (다시 시작한 "저장소#번호:단계" 목록을 돌려준다)

        - QA: 열린 에이전트 PR이 있으면 PR 감시를 다시 붙이고, 병합까지 끝났으면 병합 뒤 처리로, 둘 다 아니면 개발로 되돌린다
        - 개발: 열린 에이전트 PR이 이미 있으면 stage/qa로 옮겨 감시를 붙이고, 없으면 개발을 다시 시작
        - 기획: 대표의 답을 기다리는 이슈는 건드리지 않고, 그 밖에는 기획을 다시 시작
        - 대기: 기획으로 보낸다. 대표가 직접 옮겨 보류한 이슈, 온보딩이 끝나길 기다리는 첫 이슈, 차례가 안 온 작업은 건드리지 않는다
        - 옛 라벨(기획 및 디자인·배포): 지금 단계로 옮긴다
        - 멈춤 라벨이 붙은 이슈는 대표가 카드를 옮길 때까지 다시 시작하지 않는다
        LLM이 필요한 단계는 LM Studio가 응답할 때만 다시 시작하고, 같은 단계는 MAX_RECOVERY_ATTEMPTS번까지만 자동으로 다시 한다.
        """
        from approval import get_approval_queue
        from health import check_llm_connection

        llm_ok = (await asyncio.to_thread(check_llm_connection)).get("status") == "healthy"
        restarted: List[str] = []
        for repo in repos:
            try:
                issues = await asyncio.to_thread(self.github.get_issues, repo, "open")
            except Exception as e:
                logger.warning(f"복구 순찰: 이슈 목록을 읽지 못했습니다 ({repo}): {e}")
                await self._forget_if_deleted(repo)
                continue
            # 온보딩이 끝나면 자동으로 시작될 첫 이슈 번호들 (그 전에는 대기에 두는 것이 정상)
            waiting = {onboarding.parent_of(i.get("body")) for i in issues if onboarding.step_of(i.get("body"))}
            # ROADMAP 작업 이슈는 앞 차례가 끝날 때까지 기다린다 (한 번에 하나씩)
            waiting |= project_flow.waiting_items(issues)
            for issue in issues:
                number = issue["number"]
                labels = issue.get("labels", [])
                stage = next((l.split("/", 1)[1] for l in labels if l.startswith("stage/")), "pending")
                # 옛 라벨은 지금 단계로 보고 판단한다 (라벨 자체는 process_stage가 옮긴다)
                now = LEGACY_STAGES.get(stage, stage)
                if stage == "closed" or self._is_active(repo, number):
                    continue
                # 멈춘 이슈는 대표가 카드를 옮길 때까지 그대로 둔다
                if STOPPED_LABEL in labels:
                    continue
                if now == "kickoff":
                    # 대표의 답을 기다리는 이슈는 다시 시작하지 않는다
                    asked = get_approval_queue().get_approval_status(number, "kickoff", repo)
                    if asked and asked.get("status") == "pending":
                        continue
                # 차례가 안 온 작업은 건너뛴다 (앞 작업이 끝나야 시작)
                if now in ("pending", "kickoff", "design", "development") and number in waiting:
                    continue
                if now in ("development", "qa"):
                    pr = await asyncio.to_thread(self.github.open_agent_pull, repo, number)
                    if pr:
                        # PR 감시는 LLM 없이도 CI를 기다릴 수 있으므로 바로 다시 붙인다 (QA 칸이 아니면 QA로 옮긴다)
                        if self._take_attempt(repo, number, "delivery"):
                            if stage != "qa":
                                await asyncio.to_thread(self.github.replace_label_group, repo, number, "stage/", "stage/qa")
                                await self._broadcast_stage(number, repo, "qa")
                            self._resume_delivery(repo, number, pr)
                            restarted.append(f"{repo}#{number}:delivery")
                        continue
                    comments = await asyncio.to_thread(self.github.get_comments, repo, issue["number"])
                    last = comments[-1].get("body", "") if comments else ""
                    if has_header(last, DEPLOYED_HEADER) or last.startswith(AUTO_QA_STARTED):
                        # 병합·배포는 끝났는데 종료하기 전에(또는 자동 QA를 기다리다) 끊겼다: 개발을 다시 하지 않고 병합 뒤 처리로.
                        # 자동 QA는 최대 20분 걸리므로 순찰을 붙잡지 않게 따로 돌리고, 도는 동안은 작업 중으로 표시한다
                        self._start_after_merge(repo, number, issue.get("body"))
                        restarted.append(f"{repo}#{number}:after-merge")
                        continue
                if now == "pending":
                    # 대표가 직접 대기로 옮긴 이슈는 보류: 다시 시작하지 않는다
                    comments = await asyncio.to_thread(self.github.get_comments, repo, number)
                    if comments and (comments[-1].get("body") or "").startswith(HOLD_NOTE):
                        continue
                if now not in ("pending", "kickoff", "design", "development", "qa") or not llm_ok:
                    continue
                if self._take_attempt(repo, number, now):
                    await self.process_stage(stage, number, repo)
                    restarted.append(f"{repo}#{number}:{now}")
            # 계획 이슈는 작업을 등록하면 닫히므로 위 열린 이슈 순찰에 없다: 끊긴 단계 전환은 따로 본다
            try:
                restarted += await self.recover_stages(repo)
            except Exception as e:
                logger.warning(f"복구 순찰: 다음 단계 확인 실패 ({repo}): {e}")
        if restarted:
            logger.info(f"복구 순찰: {len(restarted)}건 다시 시작 {restarted}")
        return restarted

    def _take_attempt(self, repo: str, issue_number: int, stage: str) -> bool:
        """복구 순찰이 이 이슈·단계를 한 번 더 다시 시작해도 되는지 (한도 안이면 횟수를 세고 True)

        한도에 닿는 마지막 시도에는, 그 시도도 끝나지 않으면 한 번만 알리도록 걸어 둔다.
        """
        key = f"{repo}#{issue_number}:{stage}"
        # 단계가 바뀌었으면 이전 단계 기록은 지운다 (새 단계는 새로 센다)
        for k in [k for k in self._recovery_attempts if k.startswith(f"{repo}#{issue_number}:") and k != key]:
            del self._recovery_attempts[k]
        attempts = self._recovery_attempts.get(key, 0)
        if attempts >= MAX_RECOVERY_ATTEMPTS:
            return False
        self._recovery_attempts[key] = attempts + 1
        if attempts + 1 == MAX_RECOVERY_ATTEMPTS:
            asyncio.create_task(self._warn_give_up(repo, issue_number, "qa" if stage == "delivery" else stage))
        return True

    async def _warn_give_up(self, repo: str, issue_number: int, stage: str):
        """마지막 자동 재시도가 끝난 뒤에도 그 단계에 머물러 있으면 한 번만 알린다"""
        await asyncio.sleep(5)
        while self._is_active(repo, issue_number):
            await asyncio.sleep(30)
        try:
            issue = await asyncio.to_thread(self.github.get_issue, repo, issue_number)
            if f"stage/{stage}" not in issue.get("labels", []):
                return
            await asyncio.to_thread(
                self.github.add_comment, repo, issue_number,
                f"{RECOVERY_GIVE_UP_HEADER}\n\n{stage} 단계를 자동으로 {MAX_RECOVERY_ATTEMPTS}번 다시 시도했지만 끝나지 않았어요. "
                "위 실패 코멘트를 확인해 주세요. 원인을 해결한 뒤 상세보기의 **다시 진행** 버튼을 누르면 다시 시작해요."
            )
            mac_notify.notify(f"작업 멈춤: {repo.split('/')[-1]}#{issue_number}", f"{stage} 단계를 {MAX_RECOVERY_ATTEMPTS}번 다시 시도했지만 끝나지 않았어요.",
                              key=f"stop:{repo}#{issue_number}")
            await self._mark_stopped(repo, issue_number)
        except Exception as e:
            logger.warning(f"자동 재시도 중단 코멘트 실패 (무시): {e}")

    def _resume_delivery(self, repo: str, issue_number: int, pr: Dict[str, Any]):
        """열린 에이전트 PR의 감시를 다시 붙인다 (서버 재시작·감시 중단 뒤)"""
        owner, name = repo.split("/", 1)
        task = Task(stage=Stage.QA, issue_number=issue_number, repo_owner=owner, repo_name=name)
        self._start_delivery(task, repo, {"pr_number": pr["number"], "branch": pr["branch"], "resumed": True})

    async def _forget_if_deleted(self, repo: str):
        """GitHub에서 지워진 저장소면 기억한 목록·기록·작업 폴더에서도 지운다 (지워졌다고 확인될 때만)"""
        try:
            if await asyncio.to_thread(self.github.repo_exists, repo):
                return
        except Exception:
            return
        import designer
        import inspection_fix
        import repos
        from workspace import WorkspaceManager

        owner, name = repo.split("/", 1)
        repos.forget_repo(repo)
        inspection_fix.forget_repo(repo)
        for manager in (WorkspaceManager(), designer._workspace):
            try:
                manager.cleanup(owner, name)
            except Exception as e:
                logger.warning(f"작업 폴더 정리 실패 (무시, {repo}): {e}")
        logger.info(f"복구 순찰: 지워진 저장소의 기록을 정리했습니다 ({repo})")
