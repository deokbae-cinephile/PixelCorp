"""
복구 순찰: 서버 재시작·장애로 끊긴 작업을 찾아 사람이 칸을 옮기지 않아도 다시 시작한다 (Orchestrator가 물려받는다)
"""

import asyncio
from typing import Any, Dict, List, Optional

import onboarding
import project_flow
import mac_notify
from logger import get_logger
from task_types import (
    HOLD_LABEL, MAX_RECOVERY_ATTEMPTS, MERGED_HEADER, PRIORITY_ORDER, QNA_SKIPPED_HEADER, RECOVERY_GIVE_UP_HEADER,
    RECOVERY_INTERVAL_SECONDS, RECOVERY_START_DELAY_SECONDS, STAGE_NAMES, STOPPED_LABEL, Stage, Task, has_header, stage_of,
)

logger = get_logger("orchestrator")


def _priority(issue: Dict[str, Any]) -> int:
    label = next((l.split("/", 1)[1] for l in issue.get("labels", []) if l.startswith("priority/")), "보통")
    return PRIORITY_ORDER.get(label, PRIORITY_ORDER["보통"])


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
        - 착수: 대표의 답을 기다리는 이슈는 건드리지 않고, 그 밖에는 착수를 다시 시작
        - 대기: 착수(ROADMAP 작업은 개발)로 보낸다. 대표가 직접 옮겨 보류한 이슈, 온보딩이 끝나길 기다리는 첫 이슈, 차례가 안 온 작업은 건드리지 않는다
        - 종료 라벨인데 열려 있는 이슈: 닫고 다음 차례를 시작한다
        - 옛 라벨(기획 및 디자인·배포): 지금 단계로 옮긴다
        PR 감시를 먼저 모두 붙이고 나머지를 중요도 높음·번호순으로 줄 세운다 (뒤 이슈의 개발이 앞 PR의 감시보다 먼저 시작되지 않게).
        - 멈춤 라벨이 붙은 이슈는 대표가 카드를 옮길 때까지 다시 시작하지 않는다
        LLM이 필요한 단계는 LM Studio가 응답할 때만 다시 시작하고, 같은 단계는 MAX_RECOVERY_ATTEMPTS번까지만 자동으로 다시 한다.
        """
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
            rest = []
            for issue in issues:
                # 공개 저장소에는 누구나 이슈를 열 수 있다: 외부인의 이슈는 대표가 단계 라벨을 붙이기 전에는 시작하지 않는다
                # (라벨은 저장소에 쓸 수 있는 사람만 붙인다)
                if issue.get("trusted") is False and not project_flow._stage_label(issue):
                    continue
                try:
                    done = await self._recover_pull(repo, issue, waiting)
                except Exception as e:
                    # 이슈 하나를 읽지 못해도 나머지는 이어 간다
                    logger.warning(f"복구 순찰: 이슈 확인 실패 ({repo}#{issue.get('number')}, 다음 주기에 다시): {e}")
                    continue
                if done is None:
                    rest.append(issue)
                elif done:
                    restarted.append(done)
            for issue in sorted(rest, key=lambda i: (_priority(i), i["number"])):
                number, now = issue["number"], stage_of(issue) or "pending"
                try:
                    if not llm_ok or await self._held(repo, issue, number):
                        continue
                    if self._take_attempt(repo, number, now):
                        # 옛 라벨은 process_stage가 옮긴다
                        await self.process_stage(project_flow._stage_label(issue) or "pending", number, repo)
                        restarted.append(f"{repo}#{number}:{now}")
                except Exception as e:
                    logger.warning(f"복구 순찰: 다시 시작 실패 ({repo}#{number}, 다음 주기에 다시): {e}")
            # 계획 이슈는 작업을 등록하면 닫히므로 위 열린 이슈 순찰에 없다: 끊긴 단계 전환은 따로 본다
            try:
                restarted += await self.recover_stages(repo)
            except Exception as e:
                logger.warning(f"복구 순찰: 다음 단계 확인 실패 ({repo}): {e}")
        if restarted:
            logger.info(f"복구 순찰: {len(restarted)}건 다시 시작 {restarted}")
        return restarted

    async def _recover_pull(self, repo: str, issue: Dict[str, Any], waiting: set) -> Optional[str]:
        """모델 없이 이어 갈 수 있는 이슈(PR 감시, 병합 뒤 처리, 덜 닫힌 종료)를 처리한다.
        다시 시작했으면 "저장소#번호:단계", 건드릴 것이 없으면 빈 문자열, 단계를 다시 실행해야 하면 None"""
        from approval import get_approval_queue

        number, labels = issue["number"], issue.get("labels", [])
        now = stage_of(issue) or "pending"
        if self._is_active(repo, number):
            return ""
        if now == "closed":
            return f"{repo}#{number}:closed" if await self._finish_closing(repo, number) else ""
        # 멈추거나 보류한 이슈는 대표가 카드를 옮길 때까지 그대로 둔다
        if STOPPED_LABEL in labels or HOLD_LABEL in labels:
            return ""
        # 대표의 답을 기다리는 이슈와 차례가 안 온 작업은 그대로 둔다
        if now == "kickoff" and (get_approval_queue().get_approval_status(number, "kickoff", repo) or {}).get("status") == "pending":
            return ""
        if now in ("pending", "kickoff", "development") and number in waiting:
            return ""
        if now not in ("development", "qa"):
            return None if now in ("pending", "kickoff") else ""
        pr = await asyncio.to_thread(self.github.open_agent_pull, repo, number)
        if not pr:
            # 병합은 됐는데 종료하기 전에 끊겼으면 개발을 다시 하지 않고 병합 뒤 처리(종료)로
            return f"{repo}#{number}:after-merge" if await self._resume_after_merge(repo, number, now == "development") else None
        # PR 감시는 LLM 없이도 CI를 기다릴 수 있으므로 바로 다시 붙인다 (QA 칸이 아니면 QA로 옮긴다)
        if not self._take_attempt(repo, number, "delivery"):
            return ""
        relabel = "stage/qa" not in labels
        if relabel:
            await asyncio.to_thread(self.github.replace_label_group, repo, number, "stage/", "stage/qa")
        self._resume_delivery(repo, number, pr)
        if relabel:
            await self._broadcast_stage(number, repo, "qa")
        return f"{repo}#{number}:delivery"

    async def _finish_closing(self, repo: str, number: int) -> bool:
        """종료 라벨까지 붙고 이슈 닫기에서 끊긴 이슈: 닫고 다음 차례를 시작한다 (열려 있으면 ROADMAP의 다음 작업이 영영 기다린다)"""
        issue = await asyncio.to_thread(self.github.get_issue, repo, number)
        # 목록에는 방금 닫은 이슈가 잠깐 남아 있을 수 있다
        if issue.get("state") == "closed" or stage_of(issue) != "closed":
            return False
        body = issue.get("body")
        await asyncio.to_thread(self.github.set_issue_state, repo, number, "closed")
        self.clear_records(repo, number)
        await self._broadcast_stage(number, repo, "closed")
        comments = [c.get("body") or "" for c in await asyncio.to_thread(self.github.get_comments, repo, number)]
        if onboarding.step_of(body):
            pull = await asyncio.to_thread(self.github.last_agent_pull, repo, number)
            # 문서가 병합됐거나 기록할 문답이 없던 경우만 다음 문서로 간다 (대표가 손으로 종료한 것이 아님)
            if (pull or {}).get("merged") or any(c.startswith(QNA_SKIPPED_HEADER) for c in comments):
                await self.finish_onboarding_step(repo, body)
        else:
            await self.start_next_plan_item(repo, body, merged=any(has_header(c, MERGED_HEADER) for c in comments))
        return True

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
        name = STAGE_NAMES.get(stage, stage)
        await asyncio.sleep(5)
        while self._is_active(repo, issue_number):
            await asyncio.sleep(30)
        try:
            if not await self._card_in(repo, issue_number, stage):
                return
            from approval import get_approval_queue
            # 다시 시도한 착수가 질문을 남겼으면 끝나지 않은 것이 아니라 답을 기다리는 중이다
            if stage == "kickoff" and (get_approval_queue().get_approval_status(issue_number, stage, repo) or {}).get("status") == "pending":
                return
            await asyncio.to_thread(
                self.github.add_comment, repo, issue_number,
                f"{RECOVERY_GIVE_UP_HEADER}\n\n{name} 단계를 자동으로 {MAX_RECOVERY_ATTEMPTS}번 다시 시도했지만 끝나지 않았어요. "
                "위 실패 코멘트를 확인해 주세요. 원인을 해결한 뒤 상세보기의 **다시 진행** 버튼을 누르면 다시 시작해요."
            )
            mac_notify.notify(f"작업 멈춤: {repo.split('/')[-1]}#{issue_number}", f"{name} 단계를 {MAX_RECOVERY_ATTEMPTS}번 다시 시도했지만 끝나지 않았어요.",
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
        import design_doc
        import inspection_fix
        import repos
        from workspace import WorkspaceManager

        owner, name = repo.split("/", 1)
        repos.forget_repo(repo)
        inspection_fix.forget_repo(repo)
        for manager in (WorkspaceManager(), design_doc._workspace):
            try:
                manager.cleanup(owner, name)
            except Exception as e:
                logger.warning(f"작업 폴더 정리 실패 (무시, {repo}): {e}")
        logger.info(f"복구 순찰: 지워진 저장소의 기록을 정리했습니다 ({repo})")
